# Architecture

How OpenWarframe is put together, as of 0.6. Paths are under `src/openwarframe/`.

## The flow

```
   GAME DATA (codex/)                 YOUR ACCOUNT                     LIVE
 Public Export (DE)             public profile (sources/account/    world state (app/live.py)
 public-export-plus (pinned)      profile.py) -> account/            EE.log (live/eelog.py)
 WFCD drop tables                 snapshots, one folder per account  screen + OCR (live/ocr.py)
 warframe.market item list      inventory JSON (inventory/)
        |                          from the game session (Windows,
        v                          opt-in) or a file
   codex.sqlite                          |                               |
        \_______________________________ | ______________________________/
                                         v
                          report/  (one Report: what you have, what is missing,
                                    how to get it, mastery estimate)
                         /            |                \
                   app/            exports/            guide/
           local server + page   json, sqlite, csv,   mastery plan to MR 30
           (the desktop app)     xlsx, dashboard,     (html, pdf, docx)
                                 LLM brief
```

Principles the code keeps to:

1. **Keep the raw.** Snapshots store the profile payload verbatim (`reparse` re-reads it with
   the current codex). A profile that can't be parsed is kept on disk, not lost.
2. **Join on `uniqueName`.** The Public Export, drop data (via `codex/names.py`), the
   profile, the inventory and warframe.market (`gameRef`) all speak it.
3. **One answer per question.** Recipe logic lives in `codex/recipes.py` (`RecipeGraph`):
   ingredient counts, each item's usual recipe, what a part ends up building, how many a
   build needs. "Which relics drop now" is `codex.queries.farmable_relics`. How an item is
   obtained is a list of codes (`MissingItem.ways`, see `report/model.py`), not text matching.
4. **Degrade gracefully.** A profile alone is enough; inventory-only views say what they
   need. Offline, the app keeps the game data it has. Failures become a message, not a crash.

## Packages

| Package | What it does |
| --- | --- |
| `config.py` | `Settings` and the on-disk layout (below); a TOML writer that escapes values; moves pre-0.5 data into per-account folders. |
| `http.py` | `CachedClient`: on-disk cache with ETag/max-age, atomic writes, retries, 429 handling, stale copies when offline. |
| `fsutil.py`, `logsafe.py`, `logs.py` | Atomic writes (with retries while Windows holds a file open); masking the session key and account ids in logs; the rotating log file and crash capture. |
| `printing.py` | Prints HTML pages (guide, dashboard, brief) to PDF with a Chromium browser already on the machine, run headless. |
| `sources/static/` | Public Export (LZMA index), export-plus (fetched at a pinned commit), WFCD drops, warframe.market items and prices. |
| `sources/account/` | `profile.py` (public profile per platform), `session.py` (Windows-only, opt-in read of the game session to download the inventory). |
| `codex/` | `schema.py`, `build.py` (loaders, name resolution, drift warning), `queries.py` (`Codex`: sources, trees), `recipes.py` (`RecipeGraph`), `names.py`. |
| `account/` | `Snapshot` model, null-tolerant `parse.py`, `store.py` (skips damaged files), `sync.py`, `summary.py`. |
| `inventory/` | `parse.py`: the game's inventory JSON (wallet values must be numbers), `unwrap` for tool wrappers. |
| `report/` | `build.py` turns a snapshot (+ inventory) into a `Report`; `model.py` is its pydantic schema, published as `docs/schema/account.schema.json`. |
| `exports/` | One module per format, all rendering the same `Report`; `run.py` runs them and reports per-format failures. |
| `guide/` | The mastery planner (`mastery.py`) over the curated knowledge base in `kb/` (`kb.py`, with staleness checks), and its HTML/PDF/Word output. The Tau planner (`tau.py`, `kb/tau/`), its goal guide (`tau_goals.py`, built from the planner's output) and the Easy wins account check (`easy_wins.py`, `kb/account/`) feed the app's Tau and Easy wins views. `mysteries.py` (`kb/tau/mysteries.yaml`) feeds the Mysteries view. |
| `app/` | `server.py` (local HTTP server, 127.0.0.1 only, Host/Origin checks, launch token on changes, CSP with a script nonce), `data.py` (everything the page shows), `farm.py`, `extras.py`, `live.py`, `rewards.py` (reward watcher thread), `hotkey.py` (Windows system-wide key for the reward helper), `updater.py` (in-app update: download from GitHub releases, SHA-256 check, a swap script that rolls back on failure), `window.py` (WebView2/WKWebView window and pop-out), `static/` (the page). |
| `live/` | Reward helper pieces: `eelog.py` (log events), `clues.py` (Fornax Informer clue pickups, accusations and endings from the same log, kept per account in `clues.json`), `ocr.py` (window lookup, capture, OCR), `match.py` (fuzzy names, squad size, ranking), `reward.py`, `synthetic.py` (drawn test screens), `cli.py`. |
| `builds/` | Build suggestions for guns and frames (see Builds below). |
| `ask/` | The Ask view (see Ask below): `local.py` finds loaded models on 127.0.0.1 and streams a chat, `cloud.py` does the same with a provider's API and the player's key, `keys.py` keeps those keys in the system's credential store, `facts.py` picks the account facts for a question. |
| `cli.py` | The Typer CLI; `main()` turns known failures into a one-line message. |

## On disk

```
<data folder>/                     OPENWARFRAME_HOME, or the OS app-data folder
  config.toml                      platform, account id, a few settings
  app-prefs.json                   goals, ticks, comfort settings, remembered filters, session plan
  app-prefs.bad-<time>.json        a damaged prefs file, kept aside so nothing is lost
  codex.sqlite                     the game database (rebuilt from sources; safe to delete)
  accounts/<account id>/
    snapshots/<UTC time>.json      profile snapshots (raw + parsed); newest 30 kept, then one a week
    inventory.json                 the loaded inventory
    profile-checked                touched on every profile fetch
  cache/                           HTTP cache
  exports/                         exports and guides
  logs/openwarframe.log            rotating log (session key masked)
  live/recordings/                 saved reward screens, only when turned on (newest 30)
  backups/                         `openwarframe backup` zips
  updates/                         the last downloaded update and update.log
```

## The app

`openwarframe gui` (or `OpenWarframe.exe` / `OpenWarframe.app`) starts `app/server.py` on a
free 127.0.0.1 port and opens the page in its own window, or in a Chrome/Edge app window.
The page (`app/static/index.html`) is plain JavaScript that calls the server's JSON API.
`index.html` holds the markup; its style and script are split by area into `app/static/page/`
(`style.css`, then `core.js`, `views.js`, `filters.js`, `table.js`, `overview.js`, `shell.js`,
`rewards.js`, `focus.js`, `tau.js`, `wins.js`, `ask.js`, `render.js`, `events.js`). The server fills each
`//@include` line in when it serves the page (`server.page_source()`), so the browser still gets one page with one
script scope, and tests read the same assembled page.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/data` | Everything the page shows (built by `app/data.py`), with `meta.caps` (what works here) and freshness. |
| `GET /api/live`, `/api/reward`, `/api/update` | World state, reward helper status, new-version check. |
| `POST /api/sync`, `/api/account`, `/api/inventory`, `/api/inventory/grab` | Refresh the profile, set or change the account, load an inventory. |
| `POST /api/prefs` | Save goals, ticks and settings (server-owned settings are kept). |
| `POST /api/export`, `/api/open-folder` | Exports from the app. |
| `GET /api/build`, `/api/frame-build` | Gun and frame build suggestions for the item details. |
| `GET /api/ask` | Model servers on this computer and the chat models they have loaded. |
| `POST /api/ask` | An answer from the local model, streamed as one JSON object a line (events listed in `app/ask.py`). |
| `POST /api/update/install`, `/api/consent/forget` | Install a newer release; take back permission to read the game session. |

The server answers only requests addressed to `127.0.0.1` or `localhost` by name and, for
anything that reads account data or changes something, only from its own page (Origin).
Changes (every POST) also need the launch token the server writes into the page.
Refused requests are logged at most once a minute.

## Tests and builds

- `pytest` runs offline on small synthetic databases; tests marked `host` need Chrome or an
  OCR engine. Coverage is measured in CI with a floor (`[tool.coverage.report]`).
- CI builds the frozen app on Windows and macOS for every pull request and smoke-tests it
  (`packaging/smoke_test.py`); releases come from `.github/workflows/release.yml`.

## Builds

`builds/` suggests gun and frame builds: `weapons.py` reads a gun's stats, `mods.py` turns mod
text into numbers and decides what fits, `damage.py` applies the damage formulas, `search.py`
picks the 8 mods (with arcanes, rivens and Incarnon forms where they apply; `arcanes.py`,
`incarnon.py`), and `enemy.py` holds the target armor and health types. `frames.py` builds
frames: ability stats against survivability, with augments, shards and arcanes. `GET /api/build` and
`GET /api/frame-build` serve them to the item details. See [BUILDS.md](BUILDS.md).

## Ask

`ask/local.py` asks LM Studio (port 1234), Ollama (11434) and llama.cpp's `llama-server` (9931, or
8080 in older versions) which chat models are loaded, all at once and with a 0.5 s connect limit,
because a closed local port takes Windows about 2 s to refuse. Requests go to 127.0.0.1 only and
ignore proxy settings. It sends only the id of a model that is already loaded: naming another one
would make LM Studio load it. Ollama models with a `remote_host` run in Ollama's cloud and are
skipped.

`ask/facts.py` turns the page's data into short lines of facts. The items a question names come
first, then the sections its words ask about, then the rest while there is room. The room is the
context length the model was loaded with (4,096 tokens when the server does not say), less 35% for
the answer (700 to 8,192 tokens) and up to a quarter of what is left for earlier messages; facts
stop at 6,000 tokens. The player's name and account id are not in the facts. Lines are full phrases
("open one of your 3 Lith A8 relics"), because a 12B model misread shorter ones, and an item's general
notes are left out when each missing piece already says how to get it.

Reasoning is turned off for models whose server says it can be (`reasoning_effort: "none"` for LM
Studio, which its docs do not list for this endpoint; `think: false` for Ollama). llama.cpp has no
reliable sign of support, so its models keep their default.

`ask/lookups.py` holds four read-only tools: `look_up_item`, `list_items`, `what_drops_at` (over
`codex/drops.py`) and `more_facts`. `converse` is the loop: it streams a request, answers the lookups
the model requests, and asks again, for at most four rounds of four lookups; the fifth request forbids
more. Arguments are checked by hand, and a bad one gets an explanation the model can act on. A name
that is close to another is answered with "did you mean", never with the other item. Each result is
cut to 1,500 tokens and all of them to 6,000, or to what the model has left. Lookups are offered when
the server or provider says that the model can use tools, and at least 3,000 tokens stay for the
facts. The reminder to use them goes after the question: in the instructions, or after the facts,
Gemma 4 12B mostly ignored it.

`local.stream_chat` and `cloud.stream_chat` yield a `calls` event with a `Turn` instead of the end
when the model requests lookups. `Turn.sent` is the model's own turn the way its server wants it back,
because providers refuse one that was changed: Claude's signed thinking blocks, OpenAI's encrypted
reasoning items, Gemini's `extra_content` with a signature, and OpenRouter's `reasoning_details`.

`ask/cloud.py` knows four providers. Gemini and OpenRouter use the OpenAI chat format. OpenAI itself
gets its Responses format, because its current models take tools only there. Claude has its own reader
for the Messages API. All use httpx, which the app already has, instead of
the providers' packages. Reasoning is set as low as each model allows, and Claude requests use
Anthropic's server-side fallback, a beta that hands a question its safety filter declines to another
Claude model. These settings and the tools are optional: when a provider answers 400, the question is
sent again without them, so a setting that is withdrawn later does not break the released app. Every request goes
over HTTPS to a fixed address and redirects are not followed, so a key never reaches another host. A
request is limited to 32,000 tokens with its answer, whatever the model holds, to limit what it costs.

`ask/keys.py` uses the `keyring` package, but names its Windows Credential Manager and macOS Keychain
backends itself: keyring's own choice can fall back to plain-text files. There is no third backend, so
cloud models are not offered when the app runs from source on Linux. Tests replace the store with one
in memory (`tests/conftest.py`), so they never see a real key.

A cloud model is used only when the question names its id. When a local model was chosen and none is
loaded, the request fails instead of going to the cloud (`Ask._pick`, and `askModel` on the page).

`app/ask.py` joins them for the page. While the model is silent it sends a line every second, so
the server notices a closed page or Stop and drops the request, which ends the model's work.
