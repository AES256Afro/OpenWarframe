# Data sources

All verified on 2026-10-16 unless noted. "Join key" is how the source links to the
rest: the game's internal item path (`uniqueName`, e.g.
`/Lotus/Powersuits/Rhino/RhinoPrime`) or the node id (`SolNode94`).

## Static game data

| Source | URL | Format | Gives | Cadence | License | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| Public Export (DE, official) | `https://content.warframe.com/PublicExport/index_en.txt.lzma` then `.../PublicExport/Manifest/<file>` | LZMA-alone index, JSON manifests | 16 manifests: Customs, Drones, Flavour, FusionBundles, Gear, Keys (quests), **Recipes** (blueprints + ingredients), **Regions** (nodes), RelicArcane, Resources, Sentinels, SortieRewards, Upgrades (mods), Warframes, Weapons, Manifest (images) | On game updates; file names carry a content hash | DE's | Python's `lzma` rejects the index in auto/alone mode; decode the body after the 13-byte header as raw LZMA1 (see `spikes/poc_public_export.py`). Some manifests contain raw control characters: strip before `json.loads`. Counts today: 1,885 recipes, 841 weapons, 269 regions, 3,551 resources. |
| Public Export, other languages (DE, official) | `https://content.warframe.com/PublicExport/index_<lang>.txt.lzma` (de, es, fr, it, ja, ko, pl, pt, ru, th, tr, uk, zh, tc) | as above | Item names in that language, same `uniqueName` keys; used for reading reward screens (`codex/languages.py`) | On game updates | DE's | Downloaded only for the game language picked in the Reward helper; recipe names use `/Lotus/Language/Items/BlueprintAndItem` from warframe-public-export-plus `dict.<lang>.json`. |
| warframe-public-export-plus (calamity-inc) | `https://github.com/calamity-inc/warframe-public-export-plus` (branch `senpai`), raw files via `raw.githubusercontent.com/calamity-inc/warframe-public-export-plus/<commit>/<File>.json` | JSON | Everything DE does not export: Relics, Enemies, MissionTypes, Rewards, Vendors, Syndicates, **Challenges (achievements)**, Nightwave, Bounties, FocusUpgrades, Intrinsics, Codex, Factions, Tilesets, Boosters, Arcanes, dict.en.json | Unstated | MIT | Fetched at the commit `senpai` points to, recorded as the codex source version (`senpai@<sha>`). Falls back to the branch head, labelled `@unknown`, only if GitHub can't be asked. |
| WFCD warframe-drop-data | `https://drops.warframestat.us/data/all.json`, `info.json`, `missionRewards.json`, `relics.json`, `blueprintLocations.json`, `modLocations.json`, `enemyBlueprintTables.json`, `enemyModTables.json`, `cetusBountyRewards.json`, `zarimanRewards.json`, `sortieRewards.json`, `transientRewards.json`, `syndicates.json` | JSON | Parsed version of DE's official drop table page | Game updates (not every hotfix); `info.json` carried `modified` = 2026-10-07 today | MIT | Source page: `https://www.warframe.com/droptables` (302 to a DigitalOcean-hosted HTML). Keys are item *names*, not uniqueNames: needs a name→uniqueName map (from Public Export / warframe-items). |
| DE drop tables page (official) | `https://www.warframe.com/droptables` | HTML | The `tauRewards` section (Fornax bounty rewards), read only while WFCD's data lacks it | Game updates | DE's page | `sources/static/de_droptables.py` reads that one section into WFCD's shape when no WFCD bounty name contains "Tau Fornax", and records the page date as `de_supplement` in the codex. Sections WFCD carries are never taken from here; a failure leaves the WFCD data as it was. |
| WFCD warframe-items (`@wfcd/items`) | `https://github.com/WFCD/warframe-items` (`data/json/*.json`) | JSON | Merged item records with components, drops, images (`cdn.warframestat.us/img/<imageName>`), tradability, i18n | Automated on releases | MIT | Convenient cross-check and image source; not the primary store. |
| WFCD warframe-worldstate-data | npm `warframe-worldstate-data` | JSON | Node names, mission types, factions, sortie modifiers, syndicate names | Community | MIT | Fallback for names when Public Export lacks them. |
| warframe.market v2 | `https://api.warframe.market/v2/items` (3,893 items; each has `gameRef` = uniqueName and `slug`); orders and statistics per official docs `https://warframe.market/api_docs` | JSON | Prices and order books for tradeable items | Live | Terms on their site | No auth for reads. Use descriptive User-Agent; cache aggressively. |
| Warframe Wiki | `https://wiki.warframe.com` (ability pages, `Module:Ability/data`, `Module:Warframes/data`, Incarnon weapon pages) | wikitext / Lua | Which stats each Warframe ability scales with; frame base stats (`kb/builds/abilities.json`); Incarnon form stats and evolution perks (`kb/builds/incarnon.json`, from `kb/builds/incarnon_wiki.json` by `tools/incarnon.py`); facts in `kb/` entries | Community | CC BY-NC-SA 3.0 | Never fetched by the app: Weird Gloop's terms forbid automated access without consent and robots.txt blocks the API. Facts are extracted once from page sources saved by hand (`tools/ability_scaling.py`) and shipped with attribution and the check date. |
| browse.wf | `https://browse.wf` (`oracle.browse.wf`, `arbys.txt`, `sp-incursions.txt`) | text/JSON | Arbitration schedule, Steel Path incursions, bounty challenges, Deep Archimedea modifiers | Live | Credit requested | Secondary live source. |

## Account data

See `docs/ACCOUNT_DATA_ACCESS.md`.

| Source | URL | Gives |
| --- | --- | --- |
| Public profile (official) | `https://api.warframe.com/cdn/getProfileViewingData.php?playerId=<id>` (+ platform hosts) | Progression, stats, loadout |
| Inventory JSON (user-supplied) | local file | Everything |
| `EE.log` (local, read-only) | `%LOCALAPPDATA%\Warframe\EE.log` | Live session signals |

## Live world state

| Source | URL | Notes |
| --- | --- | --- |
| Official world state | `https://api.warframe.com/cdn/worldState.php` (PC; `api-ps4`, `api-xb1`, `api-swi`, `api-mob`, `api-and` for other platforms, all identical since Update 32) | 42 top-level sections today, about 200 KB, UTF-8. Used sections: `ActiveMissions` (fissures, `Hard` = Steel Path), `VoidStorms`, `Alerts`, `Invasions`, `Sorties`, `LiteSorties` (Archon Hunt), `SeasonInfo` (Nightwave), `VoidTraders` (Baro), `SyndicateMissions` (incl. bounties), `Goals`/`Events`/`HubEvents`, `PrimeVaultTraders` (Prime Resurgence), `DailyDeals`, `FlashSales`, `EndlessXpSchedule` (Circuit), `Conquests` (Archimedea), `KnownCalendarSeasons`, `GlobalUpgrades` (boosters), `WeeklyVaultBonusRewards`. Node ids resolve via `ExportRegions`. |
| WFCD warframe-status (`api.warframestat.us/<platform>`) | parsed, friendlier JSON | Timed out twice from this machine today (20 s and 60 s). Treat as optional, never required. |
| WFCD warframe-worldstate-parser | `https://github.com/WFCD/warframe-worldstate-parser` | Reference for field semantics when writing our own parser. |

## Reference implementations worth reading

| Project | Why |
| --- | --- |
| SpaceNinjaServer (`spaceninjaserver/SpaceNinjaServer`) | Full TypeScript types for inventory, profile, stats and login payloads; the controller that builds the public profile response. |
| WFCD profile-parser, arsenal-parser | Profile JSON parsing, mastery math. |
| Paroxity FrameHub (Apache-2.0) | Mastery checklist including mission, junction and intrinsics XP; account-ID onboarding UX. |
| Kenya-DK quantframe-react | `InventorySource` trait with profile / file / AlecaFrame implementations; SQLite local store; warframe.market client. |
| EnzCampos warframe-profile-extension | Reads the `gid` cookie from warframe.com and fetches the profile per platform. |
| AlecaFrame docs (`docs.alecaframe.com`) | Feature benchmark for the foundry/crafting-tree views. |
