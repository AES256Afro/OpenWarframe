# Changelog

What changed in each release, newest first. Releases are on
[GitHub](https://github.com/AES256Afro/OpenWarframe/releases).

## Unreleased

- **Ask: questions about your account, answered by a model on your own computer.** The new view
  finds the model you have loaded in LM Studio, Ollama or llama.cpp and uses it, with no key or
  setup. The app picks the facts for each question (what you are missing, where it drops, what is
  open now), the answer appears as it is written, and you can open the exact facts the model was
  given. Your data goes only to the model program on your computer.
- **Ask with a cloud model, if you want one.** Under **Cloud models** you can add your own API key
  for Anthropic (Claude), OpenAI (GPT), Google (Gemini) or OpenRouter. The key is kept in Windows
  Credential Manager or the macOS Keychain, never in the app's files or backups. Nothing goes to a
  cloud model unless you select one, and the page then says what is sent and to whom.
- **Ask can look things up.** When the facts for a question are not enough, the model can request
  more from the app before it answers: one item with every source, a list of your items ("which melee
  weapons do I own but have not mastered?"), or what a mission, planet, bounty or enemy drops. The
  answer says what was looked up and shows the results. This needs a model that can use tools and a
  context length of about 12,000 or more.
- **How to get an item whose relics are all vaulted:** the note now says to crack the ones you have
  first, instead of only pointing to Prime Resurgence and trading. It no longer appears for items that
  missions drop too, such as Kuva.
- **Narrow browser windows:** the sidebar no longer overlaps the title of the view.

## 0.33.0

- **One Sync now button, and a line per data source.** The six buttons at the bottom of the
  sidebar are now one **Sync now** button with three lines under it: Profile, Inventory and Game
  data, each showing how old it is ("34 min ago", "today"). Sync now refreshes the profile, reads
  the inventory when Warframe is running, and updates game data older than a week, then says what
  it did. Clicking a line refreshes only that source, and its tooltip says when it refreshes by
  itself. A dot shows whether Warframe is running. The inventory is still read only when you click.
- **The rest moved to a "…" menu.** Load inventory file, Export my account and Narrow sidebar are
  in the menu beside Sync now, with the three refresh actions under their full names.
- **The sync block no longer scrolls away.** The view list scrolls by itself, so the block stays
  at the bottom of the sidebar on any window height. Before, it sat below the fold at 1080p.
- **Views are grouped** under Plan, Right now, Gear, Inventory, Trade and Reference. Mods & arcanes
  moved up beside the other inventory views.
- **The footer shows ages** ("Profile 34 min ago") with the exact time in the tooltip.

## 0.32.1

- **No more "blueprints newer than the game data" for Helminth abilities.** The inventory keeps
  every Helminth ability (Helminth's own and each one subsumed) in its blueprint list, and some
  accounts still hold Vey Hek's old key blueprint, which DE's export no longer lists. Focus and
  Overview counted these as new blueprints and offered **Update game data**, which could never
  clear the message. They are no longer counted.

## 0.32.0

- **Mysteries page for the Fornax Informer.** Warframe's log names every clue pickup by case and
  the game's own clue number (`Manifold7`), and logs accusations, the case endings and the level
  you are in. The new Mysteries page reads it live and keeps what it saw per account in
  `clues.json`, so it survives game restarts. A matrix shows every clue of the three cases, found
  or missing; each case has a diagram of its hub and the Nightwalk next to it, what is left to
  find in each, the guides' spots with what each clipping says (and a link to pictures of each),
  where you are now and which missing clues can be there, and the accusation lock until the
  daily reset. The answer stays behind a spoiler until the game logs that the case is solved.
  Clues picked up while the app was not reading the log can be marked by hand. The guides number
  clues by their own route and say they unlock one at a time; the log shows neither holds, so
  spots are listed per area. Spots and answers are in `kb/tau/mysteries.yaml` with their sources.

## 0.31.4

- **Ranks and daily limits follow the game, not only the profile.** DE's public profile can lag
  the game: on 18 December it still showed the old Cleaving Glaive rank and none of the day's
  standing 10 minutes after the 00:00 UTC reset, while the inventory read from the game had both.
  Syndicate ranks, standing and daily limits now come from the inventory whenever it is at least
  as new as the profile (allowing for the profile's 10-minute cache). Limits read before the last
  reset count as full after it, and the app redraws at the reset without a click. The Tau page
  says which of the two the figures came from and when, and Refresh profile says when DE's copy
  has not changed yet instead of "Profile refreshed".
- **US spelling.** Text in the app and the docs uses US spelling.

## 0.31.3

- **How far your spares go tomorrow.** Once a Tau syndicate's daily limit is reached, the farming step
  says how much of the next day's turn-ins the spare cards or specimens already cover, and how
  much more fills the day or reaches the next rank. When they already fill it, the step says so,
  so farming can stop. The planner runs the same turn-in plan with a fresh daily limit
  (`tomorrow_cover`); the most that fits goes up to the rank cap, or past it when the next
  rank's sacrifice and credits are held.

## 0.31.2

- **Farm what a rank-up needs first.** In Tonight on Tau, the list of places to farm cards or
  specimens now puts the sources of items a rank-up is still short of first: the next rank's
  before later ranks', then by standing. Each such line says which rank needs it. The Fornax bounty
  level picked to earn standing also looks at later rank-ups once the next one has its cards.
  Before this, a reached limit listed level 85-90 bounties (Ace Cards, worth the most) ahead of the
  Queen and King Cards the next rank-ups ask for.

## 0.31.1

- **Later rank-ups still need.** The Tau planner now works out what the rank-ups after the next
  one ask for and you don't hold. What you hold goes to the next rank-up first. Each syndicate
  box lists these with where to get them, and so does each syndicate goal in Tonight on Tau.
  Best mix gets a "Keep the ... items later rank-ups need" reminder for cards and specimens, which are
  easy to hand in by mistake. Turn-in lists (the goal guide and the Easy wins card) end with
  what to keep.

## 0.31.0

- **Tonight on Tau: a goal guide at the top of the Tau page.** Pick a goal (Best mix, Max
  Fornax Alliance, Max Cleaving Glaive, New gear, Mastery) and get numbered steps for tonight:
  turn-ins and where to make them, the bounty level to run (the one that also drops what the
  next rank-up is short of, with third-party standing estimates marked as such), the runs and
  kills worth the most standing in specimens, uncleared Tau nodes, and where to buy what drops
  too rarely to farm. Chips show today's standing left per syndicate and when the limits reset.
  Once a limit is reached, that goal switches to farming cards or specimens for the next day.
  Built by `guide/tau_goals.py` from the planner's output and a `tonight` block per syndicate
  in `kb/tau/tau.yaml`.

- **Rank-up cards show where to buy them.** When a Fornax rank-up asks for Portau Cards you
  don't have, the Tau page now adds "Or buy from Garvon (Lastbloom Lounge): 5,000 Chips, one
  per store rotation" under the bounty that drops them. The offers are in the `vendors` list
  of `kb/tau/tau.yaml`, so any kb vendor for a sacrifice item shows the same way.

## 0.30.2

- **Tau turn-in advice respects the rank cap and later sacrifices.** The Tau page and the Easy
  wins card used to offer every card and specimen you carry, though standing past the rank's
  cap is lost and the same cards are the sacrifice for ranks 3 to 5. The syndicate box now has
  a **Do now** list: turn-ins that fill the rank without going over it or today's limit, the
  rank-up when you hold its sacrifice and credits, then turn-ins into the next rank. What later
  rank-ups ask for is kept and listed under "Kept for later rank-ups".

## 0.30.1

- **Get inventory from game works again.** Since Update 45 the game no longer keeps request
  URLs with the session key in memory, so every grab ended in "No session found in the game
  yet". The reader now also finds the key in the game's login reply. If DE refuses a key left
  from an earlier login, it tries the next one (up to three). See
  docs/ACCOUNT_DATA_ACCESS.md.

## 0.30.0

- **Tau view.** A planner for the Update 45 loot. Fornax Alliance and Cleaving Glaive show your
  rank, the standing the next rank needs (and how many days that is at your daily limit), the
  sacrifice you hold and where to get the rest, the turn-in items you carry, and today's
  standing left. Every Fornax and Perita mission and every Fornax bounty is ranked by the chance
  one run drops something you still need, and every Tau enemy by the chance per kill, with the
  full drop table one click away. Every new item (Brysko, Kullervo Prime, the new weapons,
  Caustic and Sensate mods, the Tau arcanes, the four new augments) shows what you own, the best
  source for each part, vendor costs and, on request, warframe.market prices. Vendor costs,
  syndicate ranks and how-to notes are in `kb/tau/tau.yaml` with their sources.
- **Easy wins view.** Reads your profile and inventory for things you can do now: intrinsic
  points already paid for, finished Foundry items, affordable blueprints, Catalysts, Reactors,
  adapters, lenses and Incarnon Genesis adapters not installed, loose Archon Shards, veiled
  rivens, syndicates at full standing, banked Focus, unfinished quests, uncleared junctions and
  Tau nodes (Steel Path too), open weekly rewards, currencies worth spending and Founder
  exclusives. Cards are grouped by effort and give the mastery they are worth.
- **Fornax bounties.** WFCD's drop data doesn't have the Tau bounty table yet, so the codex reads
  that one section from DE's drop tables page. Run **Update game data** to get it.
- The inventory is dated by when the file was saved, so an old file no longer looks new, and the
  Tau view says when the inventory predates Tau.
- Cleaving Glaive shows by name on the Syndicates list.

## 0.29.0

Support for Update 45: Tau (released 2026-12-09). Run **Update game data** to get the new items.

- **Star chart.** The Tau nodes on Fornax and Perita get clean names, their factions (Fornax
  Drowners, Sump Dazannah) and their mission types, including Racket, Convoy and Mayhem, which
  warframe-public-export-plus doesn't list yet. Drops for the Tau nodes match as before.
- **Mastery.** Each Tau node counts 1,000 mastery, plus 1,000 more on the Steel Path, instead of
  the Origin system's ~60. The mastery plan lists the open Tau nodes with that value.
- **Live.** Fissures on the six Fornax nodes the game data leaves out show their mission type,
  planet and faction instead of a raw node ID, and Convoy shows as a mission type. Daily standing
  names Fornax Alliance and Cleaving Glaive.
- **Syndicates.** Fornax Alliance shows by name, with its rank.
- **Weapon builds.** Sensate mods add Tau damage. With an Impact, Puncture or Slash mod Tau makes
  Bind, Marrow or Rend; the game doesn't publish how much, so the build counts the two parts
  added up and says so in its notes. Tau status raises the target's status chance (x2 at 10
  stacks), and the build panel shows the stacks. New targets: Fornax Drowners and Sump Dazannah
  with their faction modifiers; Sacrificial and Kinbound mods count against Fornax Drowners. See
  docs/BUILDS.md, "Tau damage".
- **Warframe builds.** Brysko and Kullervo Prime have ability data now, and so do Wisp, Gauss,
  Gyre and Grendel Prime, which the ability data generator had skipped.
- New Warframes, weapons and mods (Brysko, Kullervo Prime, Dabormu, Vondar, Rain & Shine,
  Vitrica Prime, Rauta Prime, Sensate mods, the reworked Impact, Puncture and Slash mod values)
  come in with the game data update and count toward mastery.

## 0.28.0

- **Build workbench.** A new view to theorycraft a Warframe and its weapons slot by slot: any
  mod in any slot (or only the mods you own), ranks, slot polarities with live capacity (matching
  halves a mod's drain, another polarity adds 25%, the aura adds double, as listed or 80%),
  aura, Exilus, arcanes, Archon Shards, Riven and Incarnon. Stats update with each edit and show
  what the edit changed.
- **Goals.** Choose what a build is for: balanced, Steel Path survival, fast clears, defense,
  Eximus-heavy or boss, solo or in a squad. A Warframe goal multiplies the existing per-ability
  weights (for example Steel Path survival: Efficiency x1.5, Duration x1.25, survivability x2.5);
  a weapon goal sets the enemy level. Each goal lists what the model can't judge for it.
- **What fits here?** Ranks every mod for a slot by how much it changes the goal score, best
  first, with the stat changes and the weight behind each, and a sentence on why the top mod
  beats the next one and your current mod. Weapons get a tip when another order of the
  elemental mods combines better.
- **Suggest for this goal** and **Fill empty slots** run the build search with the goal's
  weights, keeping what you placed, and polarize slots (Forma) when the build needs it.
- **Saved builds.** Save, name, duplicate and delete loadouts (kept in `builds.json` in the
  OpenWarframe folder, written crash-safe), compare up to three side by side, and export a build
  as text with a code another player can import.
- Item details have an **Open in the build workbench** button.

## 0.27.0

Fixes from a full audit of 0.26.0 (security, reliability, accessibility and usability).

- **Security.** The CA bundle no longer trusts the compromised emSign roots. Updates download
  only from OpenWarframe's GitHub releases, and a failed update puts the old app back and starts
  it instead of leaving none. The app's server refuses changes that don't carry a token known
  only to its own page, and the page runs only its own scripts. Logs, crash traces and saved
  reward screens mask account IDs as well as the session key. Refused requests, consent changes
  and update installs are logged. Price lookups for reward picks are spaced out.
- **Reliability.** Saving no longer fails when Windows briefly holds a file open, and updating
  game data waits for the old database to be free. A damaged settings file is set aside instead
  of being lost. Odd values in an inventory or the world state are skipped instead of breaking
  the page. Old profile snapshots are thinned (newest 30, then one a week). Error messages say
  what went wrong and what to do, and the raw error goes to the log.
- **Accessibility and usability.** At 150% text and larger the whole page scrolls, so the table
  stays visible. Exported CSV cells can't run as spreadsheet formulas. Failed saves and price
  lookups say so. Toasts with an Undo stay while you use them (Alt+U jumps there). Table rows
  open with a real button, form fields and placeholders have more contrast, headings are in
  order, and long actions show that they are working.

## 0.26.0

- **Incarnon.** Gun and melee builds for the 53 weapons with an Incarnon form choose between no
  Incarnon, evolutions on the normal attack, and the Incarnon form, and pick the best perk for
  each Evolution tier (or the one you choose). Form stats and perks come from the wiki's weapon
  pages, saved in `kb/builds/incarnon.json`; the app doesn't fetch the wiki. Genesis weapons
  start with no Incarnon, weapons born Incarnon start on the form.

## 0.25.0

- **Rivens.** Type your Riven's stats into the gun or melee build panel, one per line as the
  game shows them, plus its drain. The Riven stays in a slot and the build picks the other mods
  around it. Faction stats add to Bane and Smite mods; stats the model doesn't use (zoom,
  recoil, range) are listed as not counted. The page remembers each weapon's Riven.

## 0.24.0

- **Headshots.** Gun and melee builds have an **Aim** choice. Headshots land every hit on the
  head: x3 on most enemies (x1.5 on the Murmur and Techrot), crit headshots get x2 on the crit
  multiplier (not on Corpus humanoids), and Target Acquired, Meticulous Aim, Acuity, the scopes
  and the Deadhead and Crux arcanes are counted.

## 0.23.0

- **Damage per status type on guns.** Galvanized Aptitude, Savvy and Shot are counted (on-kill
  stacks at their maximum), using the statuses the weapon keeps up plus **Status types from other
  sources**, which is now offered for guns too. At most 16 statuses count.
- **Weapon arcanes from your inventory.** With **Only mods I own** on, the build only picks weapon
  arcanes you own.
- **Bows** get double from fire rate mods marked "(x2 for Bows)".

## 0.22.0

- **Heavy attacks.** Melee builds have an **Attack** choice: Heavy attack judges one heavy attack
  at your combo, with the weapon's heavy multiplier from the game data, Killing Blow, True Steel
  counting twice and the wind-up after mods.
- **Weapon arcanes.** Gun and melee builds fill the weapon's arcane slot with the best arcane the
  model can score (Merciless, Blight, Frostbite, Conjunction Voltage, Melee Doughty, Melee
  Animosity), or the one you pick.
- **Exilus slot on weapons.** Gun and melee builds get a 9th slot for an exilus-capable mod.
- **Stance capacity.** Melee builds count 10 more capacity for a stance in a matching slot.

## 0.21.0

- **Melee builds.** Open a melee weapon and click **Suggest a build**. It uses the same damage,
  armor, shield and status model as guns, plus the combo multiplier (Blood Rush, Weeping Wounds,
  the Gladiator set), Condition Overload (counting your weapon's statuses and any you say other
  sources keep on the target) and attack speed. Pick the combo you fight at (none, 6x, 12x).
  Against armored Steel Path enemies Slash bleeds carry most of the damage, since they ignore armor.

## 0.20.0

- **Umbral set bonus.** Umbral Intensify, Vitality and Fiber now count with their set bonus
  (Intensify x1.25 / x1.75 with 2 / 3 pieces; Vitality and Fiber x1.30 / x1.80), so builds pick
  the full set where it pays off, and the mod list shows the boosted value.
- **Arcanes in Warframe builds.** Two arcane slots. Molt Augmented, Arcane Blessing, Arcane
  Bellicose and Arcane Intention are scored from their in-game text; other arcanes trigger on
  something, so pick them in the arcane selectors and the build fills the rest.

## 0.19.0

- **Archon Shards in Warframe builds.** Choose None, 5 shards or 5 Tauforged: the build picks
  Crimson (Ability Strength, Duration) and Azure (Health, Shields, Armor) shard stats alongside
  the mods, using the wiki's stacking rules (Crimson adds to the mods' bonuses; Azure is added
  after them). With your inventory it sticks to the loose shards you own.
- **Augment mods.** The build panel lists the augments for the abilities you use, with what they
  do and whether you own them. Tick the ones you want; the rest of the build is fitted around
  them.

## 0.18.0

- **Warframe builds fill the Aura and Exilus slots.** The Exilus slot takes one exilus-capable mod
  (the Drift mods and the like). The aura is picked for what it does for your own frame (Physique,
  Stand United) or else for the capacity it adds (double its drain with a matching polarity), and
  the build now fits that extra capacity.
- **Fix:** Umbral Fiber and Steel Fiber are no longer suggested together (variants of one mod).

## 0.17.0

- **Warframe builds.** Open a Warframe and click **Suggest a build**: the app balances Ability
  Strength, Duration, Range, Efficiency and survivability by how many of the abilities you use
  scale with each stat, then picks the mods (yours, if you like). Which stats each ability uses
  comes from the Warframe Wiki's ability pages, bundled with the app (127 frames). Untick the
  abilities you don't cast and build again. See [docs/BUILDS.md](docs/BUILDS.md).
- **Licensing fix:** the Warframe Wiki is CC BY-NC-SA 3.0, not CC BY-SA, and its terms don't allow
  automated access. The docs and knowledge-base entries now say so, and the app never contacts the
  wiki (see [docs/LEGAL.md](docs/LEGAL.md)).

## 0.16.0

- **Builds count shields.** Builds are now scored by the time to kill one reference enemy:
  shields first, then health. Toxin skips shields, Magnetic raises shield damage (up to x4.25),
  armor doesn't protect shields, and health and shields grow with level (x2.5 more on the Steel
  Path). Corpus are judged on a Corpus Tech, Grineer on a Heavy Gunner, Infested on a Toxic Ancient.
  The build shows the time to kill and the damage per second to shields.

## 0.15.0

- **Builds count armor and status.** Pick Normal missions or the Steel Path (or no armor, or armor
  already stripped by your squad). Builds now count armor and how Corrosive and Heat strip it,
  Viral's extra health damage, Cold's crit bonus and the damage over time from Slash, Heat, Toxin,
  Electricity and Gas, using the wiki's current formulas. Against armored Steel Path enemies this
  picks Viral and Heat builds, as players do. The build shows direct and status damage per second
  and what the enemy ends up with (armor left, Viral and Corrosive stacks).
- **Better search:** builds can now pick two elemental mods at once (Viral needs Cold and Toxin
  together), so combined elements are no longer missed.

## 0.14.0

- **Suggested weapon builds.** Open a primary or secondary gun and click **Suggest a build**: the
  app picks the 8 mods with the most sustained damage against the enemy you choose, worked out
  from the game data and the wiki's current damage formulas (not copied from build sites). With
  an inventory it can stick to your mods at your ranks and names the best mod you're missing. It
  shows the numbers, the Forma it needs and what isn't counted yet (armor, status damage over
  time, Rivens, arcanes). See [docs/BUILDS.md](docs/BUILDS.md).
- **Game data schema 4:** weapon classes and mod compatibility tags for builds. The app updates
  the game data once on start.

## 0.13.0

- **Item names in your language.** Settings > **Item names** shows items, parts and relics in any
  of the 15 game languages across the app, Live, item details and every export. The app's own text
  stays English, and search finds the English names too. `openwarframe export --names <lang>` does
  the same from the command line (default: the app's setting).
- **Excel summary** and a few CLI lines use " · " between facts instead of a spaced hyphen.

## 0.12.0

- **Reward helper in every game language.** Pick your game client's language in the Reward helper
  view (15 languages). OpenWarframe downloads DE's item names for it once (about 1.4 MB, saved in
  the data folder) and reads reward screens in that language; the pick still shows the English
  name. Matching now keeps letters of every script and ignores accents OCR tends to drop. Japanese,
  Korean and Chinese use the taller name box. The live CLI follows the same setting. See
  [docs/I18N.md](docs/I18N.md).

## 0.11.0

- **Docs and app text.** No em or en dashes anywhere (a test keeps them out); a few app strings
  are plainer ("Remove goal", "Session done.").
- **Reward helper: read now.** A system-wide key (Windows, default Ctrl+Alt+F9, changeable or
  off) reads the reward screen on demand, without waiting for the game log. A **Read the screen
  now** button does the same in the Reward helper view and the pop-out, on Windows and macOS.

## 0.10.0

- **Update from inside the app.** When a new version is out, the sidebar shows **Update to x.y.z
  now**. One click downloads it, checks it against the release's SHA-256 list, installs it and
  reopens OpenWarframe. With the Setup .exe it runs the new installer silently (no admin prompt:
  it installs per user); with the Windows zip it swaps the files in the folder you unpacked it to;
  on a Mac it replaces OpenWarframe.app. Copies run from source still get the install command.
  This works from 0.10.0 onward: updating to 0.10.0 itself is the last manual update.
- **Internal.** The app page's style and script are split by area into `app/static/page/`; the
  server stitches them back into one page, so nothing changes for players.

## 0.9.0

- **Live: This week.** The Archon Hunt (which Archon, its three missions and the shard colour),
  the Circuit's Warframe and Incarnon Genesis picks (flagged when you own the weapon or its Prime)
  and how much syndicate standing you can still earn today.
- **Live: Varzia.** Prime Resurgence stock with Aya and Regal Aya prices; Prime gear you haven't
  mastered and relics holding parts you need come first. The Live header says how many there are.
- **Helminth.** With an inventory that has Helminth data, Focus suggests feeding a mastered base
  Warframe whose ability you haven't subsumed yet (never a Prime or Umbra).
- **Circuit pick on Focus.** When this week's Steel Path Circuit offers an Incarnon Genesis for a
  weapon you own, Focus suggests taking it.
- **Linux.** The app finds the game log in Steam's Proton prefix (every Steam library, Flatpak
  Steam too), Lutris and Wine, so "you are here" works. The README says what Linux supports.
- **Docs.** A legal checklist ([docs/LEGAL.md](docs/LEGAL.md)), an accessibility statement and
  checklist ([docs/ACCESSIBILITY.md](docs/ACCESSIBILITY.md)) and the plan for non-English game
  clients ([docs/I18N.md](docs/I18N.md)). The app footer carries the fan-project notice.
- **Tests.** Every button and field on the page must have a name a screen reader can read.

## 0.8.1

0.8.0 was tagged but never published: its Windows build failed a test. 0.8.1 is the same
release with that fixed.

- **Fix.** On Windows the app could miss a new profile sync until it was restarted, because it
  only looked in the snapshot folder again when the folder's time changed.

- **Trading.** The Sell list has a Best column (Baro or market) and links each part to its
  warframe.market page. Mods and arcanes are priced unranked and relics as Intact, and the
  Earnings totals say they are estimates.
- **Readable names.** Vendors show their in-game names (Fisher Hai-Luk, Nightwave:
  Intermission 10) with Credits, Platinum and Standing costs; finished goals show item names.
- **Live.** Invasions say which side to fight for ("Side with Grineer: 3× Detonite
  Injector"), and the mission score is explained.
- **Getting around.** Overview cards open their view, Back and Forward move between views,
  `/` searches and `?` lists the shortcuts. "Show me" opens the item's Finish card. A narrow
  sidebar for small windows.
- **How to get anything.** Open any item (Warframes, Weapons, All items...) to see where it
  comes from: the relics for its blueprint and each part with Intact and Radiant chances,
  which relics are vaulted or farmable and which you already have, missions, bounties,
  vendors and syndicates, plus what resources it needs. Items no drop table records get a
  plain answer: Kuva Lich, Sister of Parvos, Technocyte Coda, Clan Dojo research, or the
  Market. This works for items you have already leveled too.
- **Goals.** Add a goal from any item's details, reorder them, and mark them done.
- **Exports.** Readable workbook headers, Yes/No instead of TRUE/FALSE, no red for "not yet",
  print-ready pages, A4 everywhere with page numbers in Word files, one look across the PDFs,
  and no Google Fonts (exports work offline). The brief, workbook and dashboard say when a
  rank test is ready and show what changed since the last sync; the brief lists your goals
  and standing left today. The compact brief's JSON is about a quarter of the size.
- **CLI.** Export folders use local time, `exports/LATEST.txt` points at the newest one,
  `export --open` opens it and `--remember` keeps your choices. The guide no longer
  overwrites the personal copy when shared, and prints its file paths last.
- **Faster.** The app's data is sent compressed, and the game log, live data and snapshot
  folder are only read again when they change. Old cache files are cleaned up.
- **Safer.** Console profiles are fetched over HTTPS. Windows shortcuts work in folders with
  an apostrophe, and `tasklist` runs from System32.

## 0.7.0

- **Windows installer.** `OpenWarframe-v0.7.0-windows-setup.exe` installs OpenWarframe like a
  normal app: for your user only (no admin prompt) into `%LOCALAPPDATA%\Programs\OpenWarframe`,
  with a Start menu entry, an optional desktop shortcut and an uninstaller under Settings > Apps.
  Running a newer setup updates in place. Uninstalling keeps your data folder. It is not
  code-signed yet, so SmartScreen asks once (More info, then Run anyway). The zip and the
  PowerShell install line are still there.

## 0.6.2

- **Log file.** The app and the CLI write `logs/openwarframe.log` in the data folder (four
  files of at most 1 MB), crashes included, with the game session key masked.
- **`openwarframe backup`** saves goals, settings, profile history and inventory to one zip.
- **Warnings for old advice and upstream changes.** The mastery guide warns when its
  knowledge base hasn't been checked against the game for 180 days; a game-data update warns
  when an upstream source seems to have changed format.
- **Fixed:** turning off "save reward screens" or reward watching no longer switches itself
  back on after a restart; Railjack nodes no longer count as star chart nodes; refreshing an
  unchanged profile clears the "old profile" notice; the pop-out can't reopen off-screen; a
  rate-limited price check stops instead of waiting minutes; an inventory loaded before the
  account is set is kept; a damaged preferences file no longer stops the app.
- **For contributors:** the version lives only in `src/openwarframe/__init__.py`; coverage is
  measured in CI; ARCHITECTURE.md describes the code as it is.

## 0.6.1

- **Steel Path only** on Live → Fissures: shows only Steel Path fissures, and the Right now
  pick and fissure suggestions follow it. Tick-box filters are now remembered across restarts.

## 0.6.0

- The profile is fetched again on open when it is more than a day old.
- The game data's age shows, with an **Update game data** button; notices for old game
  data, an old profile, or blueprints newer than the game data.
- Offline after an update, the app keeps using the game data it has.
- **Export my account** in the app, with Open folder.
- Optional check for new versions (once a day, can be turned off).
- Filters and sort are remembered per view; the session plan survives a reload, with a
  countdown.
- Foundry timers, Live data and market prices stay current in long sessions.
- The pop-out reopens where you put it.

## 0.5.1

- Accessibility: WCAG AA contrast in both themes, text up to 200%, keyboard support for
  rows and the view list, focus kept when the page redraws, a real consent dialog, messages
  announced to screen readers.
- Text that fits your platform: console accounts are never asked to load an inventory, Mac
  players get the Mac steps.
- New players aren't nagged with late-game routines or Steel Path fissures; a glossary.
- Undo for Done and Not now; the pop-out shows how old its pick is.

## 0.5.0

- Each account's snapshots and inventory are kept in their own folder (data moves on first
  start); **Change account** in the app; changing accounts checks the new one first.
- Profile parsing survives changed or null fields; a profile that can't be read is kept.
- The CLI explains failures in one line instead of a traceback.
- Polite networking: warframe.market rate limits, 429 retries, stale copies offline.
- Exports carry on past a failing format.

## 0.4.3

- Reward helper: one misread name no longer drops two rewards from a 4-player screen;
  unsure reads are never the pick; the pick appears before prices; every round of an endless
  mission is read; the watcher no longer blocks game-data updates on Windows.
- Saving reward screens is now opt-in (newest 30 kept).

## 0.4.2

- Correct advice for Prime parts needed twice (the sell list no longer says to sell them),
  dual weapons, Legendary rank thresholds, rank-40 weapons, the star chart in the mastery
  plan, Omnia fissures and mission names. Exports use your saved inventory.

## 0.4.1

- Security: the session key is never logged; a crafted inventory file can't run script in
  the app; the local server refuses other hostnames and can't be framed; safe file writes.
- Releases are built with read-only tokens and published only once both platforms are
  attached; the installer installs pinned dependency versions.
