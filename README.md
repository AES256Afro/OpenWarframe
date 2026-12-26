<p align="center"><img src="docs/brand/logo.png" alt="OpenWarframe" width="640"></p>

# OpenWarframe

OpenWarframe is a free Windows and macOS app for Warframe players. It reads your account and shows what
you own, what you are missing, and where to get it. You can keep it open next to the game.

The screenshots below show a real account (MR 25, PC) in OpenWarframe 0.32, taken in December
2026. The macOS one is older.

## What it does

- Reads your public profile: mastery rank, the XP on every item you have leveled, and star chart
  progress.
- Reads your inventory from the running game, if you allow it: relics, blueprints, resources,
  Foundry, mods, credits and platinum.
- Matches both against the game's item lists, recipes and drop tables.
- Checks the current fissures, void storms, invasions, Baro Ki'Teer, Varzia and the week's Archon
  Hunt and Circuit picks against what you own.
- Reads the game's log file for the mission you are in, when the relic reward screen opens, and
  the Fornax Informer clues you pick up.
- Calculates mod builds for your weapons and Warframes from the game data and the published damage
  formulas.
- Shows all of it in one window, with tables you can sort, filter and export.

## What you can use it for

- Finding the frames and weapons you still need to level for your next mastery rank.
- Seeing which of your relics hold parts you need, and which open fissures they fit.
- Finding the missions that drop the parts you are missing.
- Picking a reward on the relic reward screen.
- Seeing what your spare parts, relics and mods are worth in ducats or platinum.
- Getting a short list of things to do when you have 15, 30, 60 or 90 minutes.
- Finding what your account can already do for little effort: unspent intrinsics, finished
  Foundry items, unused adapters and loose Archon Shards.
- Asking a language model on your own computer what to do next, with your account as the source.
- Planning Fornax Alliance and Cleaving Glaive ranks on Tau: what to turn in today and what to farm
  once the daily limit is reached.
- Seeing which Fornax Informer clues you are still missing and where they can be.
- Building a loadout slot by slot, or letting the app suggest mods for a goal, and comparing
  builds.
- Exporting your account to Excel, PDF, Word, CSV, JSON or SQLite.

## Download

1. Go to the [latest release](https://github.com/AES256Afro/OpenWarframe/releases/latest) and
   download `OpenWarframe-<version>-windows-setup.exe`.
2. Run it. The installer is not code-signed yet, so Windows SmartScreen asks once: click
   **More info**, then **Run anyway**. It installs for your user only (no admin prompt) into
   `%LOCALAPPDATA%\Programs\OpenWarframe`, adds OpenWarframe to the Start menu (and the desktop,
   if you tick it) and to **Settings > Apps** for uninstalling. To update, click **Update to x.y.z now**
   in the app's sidebar when it appears: it downloads, installs and reopens the new version by itself.
3. On first start the app downloads the game's item and drop data (about a minute). Then either
   click **Find my account in the game** with Warframe running, or type your account ID. The
   welcome screen explains how to find it.

![The sidebar when a newer version is out](docs/screenshots/update.png)

Prefer no installer? The same release has `OpenWarframe-<version>-windows.zip` to unzip and run
anywhere. Or install from source with one line in PowerShell, which gives you an `openwarframe`
command and a desktop icon; running it again updates the app:

```powershell
irm https://github.com/AES256Afro/OpenWarframe/releases/latest/download/install.ps1 | iex
```

The app opens in its own window, with its own taskbar button you can pin. The window uses
Microsoft Edge WebView2, which comes with Windows 10 and 11. If WebView2 is missing, the app
opens in Chrome or Edge instead. [docs/INSTALL.md](docs/INSTALL.md) covers checking the
download, antivirus warnings and uninstalling.

### macOS

Download `OpenWarframe-<version>-macos.zip` from the same release, unzip it and drag
**OpenWarframe.app** to Applications. It is not notarized, so the first time macOS blocks it: open
**System Settings > Privacy & Security** and click **Open Anyway**. Reading the inventory from the
running game is Windows only; on a Mac use **Load inventory file** (in the **…** menu beside **Sync now**). The reward helper uses Apple's
text recognition and asks for Screen Recording permission. Details in
[docs/INSTALL.md](docs/INSTALL.md#installing-openwarframe-on-macos).

### Linux

There is no Linux build yet, but the app runs from source (see
[Building from source](#building-from-source)) with `uv run openwarframe gui`. It finds the game log
in Steam's Proton prefix (any Steam library, including Flatpak Steam), Lutris and Wine, so Live's
"you are here" works. Reading the inventory from the running game and the reward helper are not
available on Linux; load an inventory file instead.

![macOS](docs/screenshots/macos.png)

![First start](docs/screenshots/first-run.png)

## Features

### Focus

Shows one task at a time: what to do, where, why, and about how long it takes. **Not now** skips
it. **I'm tired** puts quick tasks first. It also has a session planner, daily and weekly
checklists that reset with the game, goals with progress bars, and settings for larger text,
higher contrast and no animation. Only relics you own are suggested unless you turn that off.

![Focus](docs/screenshots/focus.png)

### Overview

Mastery rank and progress, how much of each category you have mastered, items you own but have
not finished leveling, Foundry status, spare Prime parts and your wallet.

![Overview](docs/screenshots/overview.png)

### What to farm

- **Missions to run:** every mission ranked by how many things you need it drops, with the best
  rotation. Missions the community commonly uses for relic farming are marked.
- **Finish an item:** each item you have not mastered, the pieces you are missing, the relics you
  own that hold them, the build cost, and the market price if you would rather buy.
- **Relics to crack:** the relics you own that hold the most parts you need.

![Missions to run](docs/screenshots/farm.png)

![Finish an item](docs/screenshots/finish.png)

![Relics to crack](docs/screenshots/crack.png)

### Easy wins

Checks your profile and inventory for things you can do now for little effort and lists them
by effort: a menu away, a mission or two, takes a while. It looks for intrinsic points you can
already spend, finished Foundry items, blueprints you can afford, Catalysts, Reactors, adapters,
lenses and Incarnon Genesis adapters not installed, loose Archon Shards (and which colors fuse),
veiled rivens, syndicates sitting at full standing, banked Focus, quests started and not
finished, uncleared junctions and Tau nodes, weekly rewards your quests have opened, currencies
with a vendor that takes them, and the Founder exclusives on your account. Each card says where
to go and how much mastery it gives.

![Easy wins](docs/screenshots/wins.png)

### Tau

**Tonight on Tau**, at the top, is a goal picker: Best mix, Max Fornax Alliance, Max Cleaving
Glaive, New gear and Mastery. Each goal is a numbered list of what to do now, built from your
profile and inventory: what to turn in and where, which bounty level to run (the one that also
drops a card your next rank-up is short of), the missions and kills that pay the most standing
in specimens, and where to buy what drops too rarely to farm. Once a syndicate's daily limit is
reached, its goal switches to farming cards or specimens to turn in the next day, and says how
much of the next day the spares you hold already cover. Each
syndicate also lists what the rank-ups after the next one still need, so the cards and
specimens they ask for are not turned in by mistake.

A planner for the Update 45 loot. **Fornax Alliance** and **Cleaving Glaive** show your rank,
how much standing the next rank needs and how many days that is at your daily limit, the
sacrifice items you hold and where to get the rest, and the turn-in items you carry. **Do now**
lists what to turn in: only as much as the rank can still hold and today's limit allows, then
the rank-up when you hold its sacrifice, then more turn-ins. Cards and specimens that a later
rank-up asks for are kept back. **Missions
and bounties** ranks every Fornax and Perita mission and every Fornax bounty by the chance one
run drops something you still need; **Enemies** does the same per kill (Sump Dazannah for the
Caustic mods, the Hokra Brothers on the Steel Path for their arcanes). **Every new Tau item**
lists the Warframes, weapons, mods, arcanes and Primes with what you own, the best source for
each part, vendor costs, and warframe.market prices on request. Drop chances come from DE's drop
tables; vendor prices and rank costs come from `kb/tau/tau.yaml`, which links its sources.

![Tonight on Tau](docs/screenshots/tau.png)

### Mysteries

The three Fornax Informer cases. Every clue you pick up is read from the game's log as it happens,
by the game's own clue number, with when and where you found it, so the page shows exactly which
clue is missing: inside the hub, or on the Nightwalk next to it. Each case has a diagram of the
hub and its Nightwalk with the clues still to find, the guides' spots with what each clipping
says, where you are now and what can be found there, the accusation lock until the daily reset,
and the answer behind a spoiler. Clues picked up while OpenWarframe was not reading the log can
be marked by hand.

![Mysteries](docs/screenshots/mysteries.png)

### Ask

Type a question about your account ("What should I farm tonight?", "How do I get Wisp Prime?") and
a language model answers it: one running on your own computer, or a cloud model if you add your own
API key.

![Ask](docs/screenshots/ask.png)

**On your own computer:** free, and there is no key or account to set up. The app finds the model
you have loaded in one of these programs:

- [LM Studio](https://lmstudio.ai/download): download a model in its Discover tab, load it in the
  Chat tab, then turn on **Start server** in the Developer tab.
- [Ollama](https://ollama.com/download): run `ollama run` with a model from
  [its list](https://ollama.com/library).
- [llama.cpp](https://github.com/ggml-org/llama.cpp/releases): start `llama-server` with a model
  file, on port 9931 or 8080.

With several models loaded you choose one from a list. The app never loads a model by itself.

The app works out the facts (what you are missing, where it drops, the chances, what is open right
now) and the model puts them into an answer. Name an item to get its exact sources. Models get
things wrong, small ones more often, so **What the model was told** under each answer shows
the facts it was given. It does not suggest mod builds; Build workbench calculates those.

When those facts are not enough, the model can look things up in the app's data before it answers:

- one item: how many you have, what is missing, every source with its chance, what it is used for
- a list of your items, such as the melee weapons you own but have not mastered
- what a mission, planet, bounty, activity or enemy drops, with what you still need marked
- the full list behind a section of the facts

The answer then starts with what it looked up, and the results are under **What the model was told**.
Lookups read data the app already has. They change nothing and go nowhere online. They need a model
that can use tools (most recent ones can) and, on your own computer, a context length of about 12,000
or more.

Load the model with a context length between 12,000 and 32,768 tokens. With 8,192 it answers without
lookups, with 4,096 it sees only part of your account, and a very long context only takes memory: Gemma 4 12B is a 7 GB file, but took 15 GB
when loaded with 262,144 tokens. A model that shares the graphics card with Warframe can slow the
game while it answers.

Some models reason at length before they answer. The app turns that off where LM Studio or Ollama
allows it, because the facts are already worked out: it cut one answer from 61 to 8 seconds. Models
that always reason, such as DeepSeek R1, take longer.

**In the cloud (optional):** open **Cloud models** in Ask, choose a service and paste an API key you
made there. The company charges your account for each answer. An answer with lookups costs more,
because the question and the facts are sent again with the results, up to four times.

| Service | Make a key | Prices |
|---|---|---|
| Anthropic (Claude) | [API keys](https://platform.claude.com/settings/keys) | [prices](https://platform.claude.com/docs/en/about-claude/pricing) |
| OpenAI (GPT) | [API keys](https://platform.openai.com/api-keys) | [prices](https://openai.com/api/pricing/) |
| Google (Gemini) | [API keys](https://aistudio.google.com/apikey) | [prices](https://aistudio.google.com/docs/pricing), with a free tier |
| OpenRouter (many companies) | [API keys](https://openrouter.ai/settings/keys) | [prices](https://openrouter.ai/models), shown in the model list |

The app checks the key and then keeps it in Windows Credential Manager or the macOS Keychain, not in
its own files or backups. A cloud model answers only while you have it selected in the **Model**
list: when your local model is not loaded, the app says so and sends nothing to the cloud. Each
answer shows how many tokens were sent and written. With Claude, a question its safety filter
declines is passed to another Claude model, and the answer says so.

### Live

Current fissures, void storms, invasions and Baro Ki'Teer, matched to your relics and needs. It
also shows which mission you are in, read from the game's log file. **This week** lists the Archon
Hunt, the Circuit's Warframe and Incarnon picks (flagged when you own the weapon) and how much
syndicate standing you can still earn today. **Varzia** shows the Prime Resurgence stock, with the
Prime gear you haven't mastered and the relics holding parts you need first.

![Live fissures](docs/screenshots/live.png)

![Invasions](docs/screenshots/invasions.png)

![This week](docs/screenshots/weekly.png)

![Varzia](docs/screenshots/varzia.png)

### Reward helper

When the relic reward screen opens, the app reads the reward names from your screen with
Windows' built-in text recognition. It then ranks them: parts you need first, then vaulted parts,
then market price, then ducats. A small window can stay on top of the game to show the pick.
If a screen is missed, press Ctrl+Alt+F9 (Windows, configurable) or click **Read the screen now**
to read it on demand. If your game isn't in English, set **Game language** in the Reward helper view.

![Reward helper](docs/screenshots/rewards.png)

![Pop-out window](docs/screenshots/reward-popout.png)

### Warframes, weapons and companions

Every masterable item with its status: mastered, leveling, never leveled, owned or not owned. It
also shows the mastery rank required, how to get the item, and whether you can get it now.

![Warframes](docs/screenshots/warframes.png)

Open a primary, secondary or melee weapon to get a **suggested build**: the 8 mods with the most damage
against the enemy you pick, calculated from the game data and the current damage formulas, using
only your mods if you like. Open a Warframe to get one balanced for the abilities you use.
[docs/BUILDS.md](docs/BUILDS.md) explains what both count and what they don't yet.

![Suggested build for Rubico Prime against Steel Path enemies](docs/screenshots/build.png)

### Build workbench

Theorycraft a whole loadout: pick a Warframe you own and its primary, secondary and melee, then
put any mod in any slot (or only the mods you own), set ranks and slot polarities, and choose
the aura, Exilus, arcanes, Archon Shards, Riven and Incarnon. The numbers update with every
change, with what each edit did: ability Strength, Duration, Range and Efficiency, effective
health and energy for the frame; time to kill, damage, crit and status for weapons. Pick what
the build is for (Steel Path survival, fast clears, defense, Eximus, bosses; solo or in a
squad) and **What fits here?** ranks every mod for a slot by how much it helps that goal, with
the numbers behind each one. **Suggest for this goal** fills a build from scratch, **Fill empty
slots** keeps what you placed. Save, name, duplicate and delete builds, compare up to three side
by side, and share one as text that another player can import. Each goal lists what it can't
judge. [docs/BUILDS.md](docs/BUILDS.md#build-workbench) has the weights.

![Build workbench: Saryn Prime suggested for Steel Path survival](docs/screenshots/workbench.png)

### Relics

Every relic, with how many you own at each refinement, the parts you still need, how many of its
rewards are vaulted, and market prices.

![Relics](docs/screenshots/relics.png)

### Blueprints, Foundry and resources

- **Blueprints:** what you own, what is ready to build, and what each build costs.
- **Foundry:** what is ready to claim and what is still building.
- **Resources:** how much you have, how much your blueprints need, and where to farm the rest.

![Blueprints](docs/screenshots/blueprints.png)

![Foundry](docs/screenshots/foundry.png)

![Resources](docs/screenshots/resources.png)

### Earnings and sell list

What your spare Prime parts are worth in ducats, and what your spares, relics and mods sell for
on warframe.market. The sell list keeps one of any part you still need for a build.

![Earnings](docs/screenshots/earnings.png)

![Sell list](docs/screenshots/sell.png)

### Mods and arcanes

Every mod and arcane you own, with counts, spares, best rank and market price.

![Mods and arcanes](docs/screenshots/mods.png)

### Can't get yet

Items you cannot get right now, and why: mastery rank, syndicate standing, vaulted, or event only.

![Can't get yet](docs/screenshots/locked.png)

### All items

Every masterable item in one list. Open one to see how to get it and each of its parts: every
relic that holds them with the chance at each refinement, which of those relics you own, whether
they are vaulted, and what else the build needs.

![How to get Hydroid Prime](docs/screenshots/item-howto.png)

### Exports

**Export my account** in the app (in the **…** menu beside **Sync now**; or `openwarframe export` from the command line) writes your account as JSON, SQLite, CSV, an Excel
workbook, an account dashboard (HTML, PDF and Word), and a summary sized for ChatGPT, Claude or
another AI model. `openwarframe guide mastery` writes a step-by-step plan to mastery rank 30 that
covers every remaining rank test.

![Account dashboard](docs/screenshots/dashboard.png)

![Road to mastery 30](docs/screenshots/guide.png)

More screenshots are in [docs/screenshots](docs/screenshots).

## Where the data comes from

- **Your public profile:** the same page the in-game profile viewer uses. It only needs your
  account ID.
- **Your inventory:** not public. With your permission, **Get inventory from game** finds your
  login session in the running game's memory (read-only), downloads your inventory from Digital
  Extremes with it, and then forgets it. You can also load an inventory file instead.
- **Game data:** Digital Extremes' official item lists and drop tables, plus community data from
  [warframe-public-export-plus](https://github.com/calamity-inc/warframe-public-export-plus) and
  [WFCD warframe-drop-data](https://github.com/WFCD/warframe-drop-data).
- **Live events:** Digital Extremes' official world state feed.
- **Prices:** [warframe.market](https://warframe.market), only when you ask for them.

Your data is saved in `%LOCALAPPDATA%\OpenWarframe` on Windows and
`~/Library/Application Support/OpenWarframe` on macOS. Details:
[docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).

## Privacy and risk

- The app sends requests to Digital Extremes, GitHub, drops.warframestat.us and warframe.market.
  Once a day it also asks GitHub whether a newer OpenWarframe is out; turn that off under
  **Comfort** on the Focus screen.
  Nothing about you is sent anywhere else, unless you choose a cloud model in Ask (below). There
  is no account to create and no tracking.
- With a local model, Ask sends your question and facts about your account to the model program on
  your own computer (127.0.0.1) and nowhere else, and only when you ask something. Ollama's cloud
  models are not used. If you link devices with LM Studio's
  [LM Link](https://lmstudio.ai/docs/lmlink), LM Studio may run the model on another of your linked
  devices.
- With a cloud model, which needs your own API key, Ask sends the company you chose your question,
  the earlier messages in that conversation, the facts shown under the answer (what you own and
  build, your Mastery Rank, what is open now) and the results of the lookups the model requests. Your player name and account ID are not included.
  What the company does with it is up to its terms: with a free Gemini key, Google
  [may use it to improve its products, and people may read it](https://aistudio.google.com/docs/terms).
  While a key is saved, opening Ask also asks that company which models it has.
- Reading the game's memory only happens when you click **Get inventory from game**, and the app
  asks before the first time. Digital Extremes' terms mention programs that read the game's
  memory, and their policy is that third-party tools are used at your own risk; an account could
  be suspended or banned for it. Everything else in the app works without it. You can take your
  permission back at any time under **Comfort** on the Focus screen, or with
  `openwarframe inventory forget-consent`.
- The reward helper only reads the game's log file and takes screenshots of the game window. It
  never touches game memory or sends key presses. It only saves the screens it reads if you
  turn that on (to help fix misreads); it then keeps the newest 30 in your data folder.
- The app never asks for your password and never changes anything in the game.

More detail: [docs/ACCOUNT_DATA_ACCESS.md](docs/ACCOUNT_DATA_ACCESS.md).

## Command line

The app covers everyday use. The setup and the zip also include `openwarframe-cli.exe` (installed
as `openwarframe` by the PowerShell line) for exports:

| Command | What it does |
| --- | --- |
| `gui` | Open the app (`--shortcut` adds a desktop icon) |
| `sync` | Download your public profile |
| `inventory grab` | Download your inventory from the running game |
| `inventory import <file>` | Load an inventory file |
| `inventory forget-consent` | Take back permission to read the game session |
| `export` | Write your account to JSON, SQLite, CSV, Excel, HTML, PDF and Word |
| `guide mastery` | Write your plan to mastery rank 30 (`--pdf`, `--docx`) |
| `codex sources "<item>"` | Where to get an item |

Run `openwarframe --help` for the full list.

## Building from source

You need [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-groups
```

```bash
uv run openwarframe gui
```

```bash
uv run pytest -q
```

The Windows installer and the release zips (Windows and macOS) are built by [.github/workflows/release.yml](.github/workflows/release.yml) when a
version tag is pushed. The icon and logo come from [docs/brand/icon.svg](docs/brand/icon.svg); run
`uv run python packaging/render_brand.py` after changing it.

## Credits and license

MIT licensed; see [CONTRIBUTING.md](CONTRIBUTING.md). Game data keeps its own license and is
credited in [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md). OpenWarframe is a fan project. It is not
made by or affiliated with Digital Extremes; Warframe is a trademark of Digital Extremes Ltd.
[docs/LEGAL.md](docs/LEGAL.md) lists what we owe to each source and library.
[docs/ACCESSIBILITY.md](docs/ACCESSIBILITY.md) says what works for keyboard, screen-reader and
low-vision users and what doesn't yet. Item names can be shown in any of the 15 game languages (Settings > Item names), and the reward
helper reads all of them; the app's own text is English ([docs/I18N.md](docs/I18N.md)).
