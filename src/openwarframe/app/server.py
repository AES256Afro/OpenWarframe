"""A tiny local web server that hosts the desktop app.

It listens on 127.0.0.1 only, on a free port. On Windows the page opens in OpenWarframe's
own WebView2 window (window.py), which has its own taskbar button; the app stops when it is
closed. Otherwise, or with OPENWARFRAME_BROWSER_WINDOW set, it opens in a Chrome or Edge
"app" window (no tabs, no address bar) and stops a short while after that window is closed.
"""

from __future__ import annotations

import contextlib
import functools
import gzip
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..config import Settings, load_settings
from ..fsutil import atomic_write_text

log = logging.getLogger(__name__)
# The browser-window page pings every 10 s, but browsers slow timers in hidden or minimised
# windows to about once a minute, so the server waits well past that before stopping.
IDLE_SECONDS = 150
PRICE_MAX_AGE = 6 * 3600  # market prices are re-checked after six hours, even in a long session
LIVE_MAX_AGE = 45  # seconds the Live tab's answer is reused (sooner when EE.log changes)
GZIP_MIN = 1024  # smaller responses are sent as they are
MAX_NAME_IDS = 500  # /api/names answers at most this many ids per request
PROFILE_REFRESH_HOURS = 24  # the profile is fetched again on open once it is this old
GAME_RUNNING_MAX_AGE = 20  # seconds the "is Warframe running" answer is reused
RELEASES_API = "https://api.github.com/repos/AES256Afro/OpenWarframe/releases/latest"
MAX_BODY = 64 << 20
SERVER_SETTINGS = (
    "reward_watch",
    "save_recordings",
    "capture_hotkey",
    "game_language",
    "names_lang",
)  # changed by their own endpoints, not the page  # an inventory file is a few MB; anything this big is not one of ours

# The page only ever talks to this server. These headers stop other sites from framing it
# (clickjacking the consent button) and stop injected markup from loading or sending anything.
# Scripts run only with the nonce the page was served with, so injected markup can't run any.
# Styles stay inline-friendly: the page sets style attributes, and CSS can't send anything out.
CSP = (
    "default-src 'self'; script-src 'self'{nonce}; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
TOKEN_HEADER = "X-OpenWarframe-Token"
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP.format(nonce=""),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class AppState:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.lock = threading.Lock()
        # changes need this; only the page this server serves knows it (new every launch)
        self.token = secrets.token_urlsafe(24)
        self.cache: dict | None = None
        self.cache_fp: tuple | None = None
        self.status = ""
        self.last_ping = time.monotonic()
        self.prices: dict[str, dict] = {}  # id -> price, with "_at" (time.time()) for expiry
        self.codex_warning: str | None = None
        self._game_running: tuple[float, bool] = (float("-inf"), False)
        self.update_info: dict | None = None
        self.release: dict | None = None  # the newest GitHub release, for the in-app update
        self.updating = False
        from .rewards import RewardWatcher

        prefs = self.get_prefs().get("settings", {})
        self.rewards = RewardWatcher(
            settings,
            save_recordings=bool(prefs.get("save_recordings")),
            language=str(prefs.get("game_language") or "en"),
        )
        from .hotkey import GlobalHotkey

        self.hotkey = GlobalHotkey()
        self.prefs_lock = threading.Lock()
        self.windows = None  # NativeWindows when the app has its own window
        self._live: tuple[tuple, float, dict] | None = None  # (key, time.monotonic(), answer)
        self.clue_watcher = None  # live.clues.ClueWatcher, made on the first Mysteries request

    @property
    def inventory_path(self) -> Path:
        return self.settings.inventory_path

    def _fingerprint(self) -> tuple:
        """Changes whenever a newer snapshot, inventory or game database lands on disk."""
        s = self.settings

        def stamp(p: Path):
            try:
                st = p.stat()
                return (st.st_mtime_ns, st.st_size)
            except OSError:
                return None

        latest = self._latest_snapshot()
        return (
            latest.name if latest else None,
            stamp(latest) if latest else None,
            stamp(self.inventory_path),
            stamp(s.codex_path),
            stamp(s.home / "names" / f"{self.names_lang}.json"),  # names refreshed or language changed
            self.names_lang,
            datetime.now(UTC).date().isoformat(),  # daily limits refill at 00:00 UTC
        )

    def _latest_snapshot(self) -> Path | None:
        """Newest snapshot file: one quick scan of the folder, no sorting.

        Snapshot names are UTC timestamps, so the largest name is the newest. Caching on the
        folder's modified time missed new files on Windows, where that time can lag behind.
        """
        try:
            with os.scandir(self.settings.snapshots_dir) as it:
                newest = max((e.name for e in it if e.name.endswith(".json") and e.is_file()), default=None)
        except OSError:
            return None
        return self.settings.snapshots_dir / newest if newest else None

    def ensure_codex(self) -> str | None:
        """Build or update the game database when it is missing or older than this code.

        Returns an error message, or None when the database is ready.
        """
        from ..codex import codex_schema_version, update_codex
        from ..codex.schema import READABLE_FROM, SCHEMA_VERSION

        have = codex_schema_version(self.settings.codex_path)
        if have >= SCHEMA_VERSION:
            return None
        self.status = "Updating the game database (first run after an update can take a minute)…"
        try:
            update_codex(self.settings)
            self.codex_warning = None
        except PermissionError:
            log.warning("codex update could not replace the database file", exc_info=True)
            return (
                "The game database is out of date but the file stayed in use, so it could not be "
                "replaced. Close every OpenWarframe window (and the command-line tool, if it is "
                "running), then open OpenWarframe again."
            )
        except Exception as exc:  # noqa: BLE001
            if have >= READABLE_FROM:
                # offline after an update: the old database still works, so keep going with it
                self.codex_warning = (
                    f"The game data could not be updated ({exc}), so you are seeing the data you already "
                    "had. Some newer details may be missing until it updates."
                )
                log.warning("codex update failed, using the existing database: %s", exc)
                return None
            if have > 0:
                return (
                    f"The game database is out of date and could not be updated ({exc}). "
                    "Check your internet connection."
                )
            return f"The game database could not be downloaded ({exc}). Check your internet connection."
        finally:
            self.status = ""
        return None

    def build(self, *, force: bool = False) -> dict:
        with self.lock:
            fp = self._fingerprint()
            if self.cache is not None and not force and fp == self.cache_fp:
                return self.cache
            problem = self.ensure_codex()
            if problem:
                return {"error": problem, "can_update": True}
            fp = self._fingerprint()  # the database may have just been replaced
            from ..account.store import SnapshotStore
            from ..account.sync import reparse, with_inventory_standing
            from ..codex import Codex
            from ..inventory import load_inventory
            from ..report import build_report
            from .data import build_app_data

            s = self.settings
            if not s.codex_path.exists():
                return {"error": "No game database yet. Run: openwarframe codex update"}
            try:
                snap = SnapshotStore(s.snapshots_dir).load("latest")
            except FileNotFoundError:
                return {
                    "error": "Connect your Warframe account to get started."
                    if not s.account_id
                    else "Your profile has not been fetched yet.",
                    "setup": True,
                    "has_account": bool(s.account_id),
                }
            inv_error = None
            try:
                inv = load_inventory(self.inventory_path) if self.inventory_path.exists() else None
            except Exception as exc:  # noqa: BLE001 - shown in the app instead of silently ignored
                log.warning("inventory unreadable: %s", exc)
                inv, inv_error = (
                    None,
                    f"Your inventory file could not be read ({exc}). Get it from the game again.",
                )
            codex = Codex(s.codex_path)
            try:  # always close, so a failed build never leaves the database file locked
                parsed, standing_from = with_inventory_standing(reparse(snap, codex), inv, codex)
                report = build_report(parsed, codex, inventory=inv)
                standing_left = dict(parsed.progression.daily_affiliations)
                data = build_app_data(report, codex, inv, daily_left=standing_left)
                data["meta"]["standing_left"] = standing_left
                data["meta"]["standing_from"] = standing_from
                tr = self._translator(codex.conn)
                if tr:
                    tr.strings({k: v for k, v in data.items() if k != "meta"})
                data["meta"]["names_lang"] = tr.lang if tr else "en"
                from ..codex.languages import LANGUAGES

                data["meta"]["languages"] = [[c, label] for c, (label, _) in LANGUAGES.items()]
            finally:
                codex.close()
            data["meta"]["inventory_error"] = inv_error
            self.cache, self.cache_fp = data, fp
            return self.cache

    def fetch_prices(
        self, ids: list[str], limit: int = 80, kind: str = "relics", stats: dict | None = None
    ) -> dict:
        """Lowest and typical sell price on warframe.market for up to `limit` rows (cached 6 h)."""
        from ..http import CachedClient
        from ..sources.static.market import top_prices

        if kind not in ("relics", "sell", "mods", "pieces", "tau"):
            raise ValueError("unknown price list")
        data = self.build()
        if kind == "pieces":
            rows_ = [p for c in data.get("farm", {}).get("finish", []) for p in c["pieces"]]
        elif kind == "tau":
            rows_ = (data.get("tau") or {}).get("items") or []
        else:
            rows_ = data.get(kind, [])
        slugs = {r["id"]: r.get("slug") for r in rows_ if r.get("id")}
        bases = self._price_bases({s for s in slugs.values() if s})
        client = CachedClient(self.settings.cache_dir)
        out: dict[str, dict] = {}
        failed = 0
        rate_limited = False
        try:
            for rid in ids[:limit]:
                slug = slugs.get(rid)
                if not slug:
                    continue
                if rid in self.prices and time.time() - self.prices[rid].get("_at", 0) < PRICE_MAX_AGE:
                    out[rid] = self.prices[rid]
                    continue
                try:
                    price = top_prices(client, slug, **bases.get(slug, {}))
                except Exception as exc:  # noqa: BLE001
                    log.warning("price for %s failed: %s", slug, exc)
                    failed += 1
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                    if status == 429:  # rate limited: return what we have instead of waiting minutes
                        rate_limited = True
                        break
                    continue
                finally:
                    if client.last_was_network:  # failed or stale, a request still went out
                        time.sleep(0.34)  # warframe.market asks for at most 3 requests a second
                price["_at"] = time.time()
                self.prices[rid] = out[rid] = price
        finally:
            client.close()
        with self.lock:  # these rows live in the shared cache that /api/data serialises
            for r in rows_:
                if r.get("id") in self.prices:
                    r["price"] = self.prices[r["id"]]["typical"]
        if stats is not None:  # so the page can tell "no prices" from "no connection"
            stats.update(failed=failed, rate_limited=rate_limited)
        return out

    def _price_bases(self, slugs: set[str]) -> dict[str, dict]:
        """slug -> top_prices filter: mods and arcanes at rank 0, relics Intact."""
        import sqlite3

        from ..sources.static.market import price_basis

        if not slugs or not self.settings.codex_path.exists():
            return {}
        out: dict[str, dict] = {}
        try:
            # as_uri escapes "#", "%" and spaces, which a plain f"file:{path}" would misread
            conn = sqlite3.connect(self.settings.codex_path.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                for slug, tags in conn.execute("SELECT slug, tags FROM market_item"):
                    if slug in slugs:
                        try:
                            out[slug] = price_basis(json.loads(tags or "[]"))
                        except ValueError:
                            continue
            finally:
                conn.close()
        except sqlite3.Error as exc:
            log.warning("could not read market tags: %s", exc)
        return out

    def names(self, ids: list[str]) -> dict[str, str]:
        """Display names for uniqueNames (goals saved by id), from the game database."""
        from ..codex import Codex

        ids = [i for i in dict.fromkeys(ids) if i][:MAX_NAME_IDS]
        if not ids or not self.settings.codex_path.exists():
            return {}
        codex = Codex(self.settings.codex_path)
        try:
            return {i: codex.display_name(i) for i in ids}
        finally:
            codex.close()

    def how_to_get(self, uid: str, limit: int | None = None) -> dict:
        """Every known way to get one item, its blueprint and parts (for the item details).

        ``limit`` is how many direct sources to list, when the usual few are not enough."""
        from ..codex import Codex
        from ..codex.howto import MAX_SOURCES, how_to_get

        if not uid or not self.settings.codex_path.exists():
            return {"error": "No game data yet."}
        owned: dict[str, int] = {}
        inv = self.inventory_or_none("relic details")  # a damaged inventory only loses the "you have" marks
        if inv:
            owned = {r: sum(c.values()) for r, c in inv.relics.items()}
        with Codex(self.settings.codex_path) as codex:
            if codex.item(uid) is None:
                return {"error": "That item isn't in the game data."}
            answer = how_to_get(codex, uid, owned, limit or MAX_SOURCES)
            tr = self._translator(codex.conn)
            return tr.strings(answer) if tr else answer

    def capabilities(self) -> dict:
        """What this computer and account can do, so the page never offers the impossible.

        ``game_here``: the account plays on PC, so the game can run on this computer (a
        console or mobile account can't use the game log, the inventory reader or the reward
        helper). ``grab``: reading the inventory from the running game works here (Windows and
        a PC account). ``ocr``: text recognition for the reward helper.
        """
        from ..sources.account import session
        from ..sources.account.profile import PLATFORM_LABELS
        from .rewards import ocr_available

        game_here = (self.settings.platform or "pc") == "pc"
        return {
            "game_here": game_here,
            "grab": bool(session.SUPPORTED and game_here),
            "ocr": bool(game_here and ocr_available()),
            "platform_label": PLATFORM_LABELS.get(self.settings.platform or "pc", self.settings.platform),
            "os": "mac"
            if sys.platform == "darwin"
            else "windows"
            if sys.platform == "win32"
            else "linux"
            if sys.platform.startswith("linux")
            else "other",
        }

    def apply_hotkey(self) -> dict:
        """Register the "read the reward screen now" key from the settings (default Ctrl+Alt+F9).

        Only where the reward helper can work: a PC account with text recognition here.
        """
        from .hotkey import DEFAULT

        spec = self.get_prefs().get("settings", {}).get("capture_hotkey", DEFAULT)
        caps = self.capabilities()
        if not (caps["game_here"] and caps["ocr"]):
            spec = None
        return self.hotkey.start(spec, lambda: self.rewards.capture_now("hotkey"))

    def set_game_language(self, lang: str) -> dict:
        """The game client's language: reward names are read in it. Downloads its names once."""
        from ..codex.languages import LANGUAGES, load_names
        from ..http import CachedClient

        if lang not in LANGUAGES:
            return {**self.reward_status(), "error": f"Unknown language {lang!r}."}
        if lang != "en":
            client = CachedClient(self.settings.cache_dir)
            try:
                names = load_names(self.settings.home, lang, client)
            finally:
                client.close()
            if not names:
                return {
                    **self.reward_status(),
                    "error": f"Could not download the {LANGUAGES[lang][0]} item names. Check your connection.",
                }
        self.save_prefs(json.dumps({"settings": {"game_language": lang}}).encode())
        self.rewards.language = lang
        return self.reward_status()

    def refresh_names(self) -> None:
        """After a game-data update: the chosen language's names, newly built if DE's changed."""
        from ..codex.languages import load_names
        from ..http import CachedClient

        lang = self.rewards.language
        if lang == "en":
            return
        client = CachedClient(self.settings.cache_dir)
        try:
            load_names(self.settings.home, lang, client, refresh=True)
        finally:
            client.close()

    @property
    def names_lang(self) -> str:
        return str(self.get_prefs().get("settings", {}).get("names_lang") or "en")

    def _translator(self, conn):
        from ..codex.translate import translator

        return translator(self.settings.home, conn, self.names_lang)

    def build_for(
        self,
        uid: str,
        *,
        target: str | None,
        owned_only: bool,
        stacks: bool,
        level: str = "sp",
        stripped: bool = False,
        combo: float = 12.0,
        extra_status: float = 0.0,
        attack: str = "normal",
        arcane: str | None = None,
        aim: str = "body",
        riven: str = "",
        riven_drain: int = 18,
        incarnon: str | None = None,
        perks: dict[int, str] | None = None,
    ) -> dict:
        """A suggested mod build for one gun or melee weapon (builds.search)."""
        from ..builds.search import suggest
        from ..builds.weapons import NotAGun
        from ..codex import Codex

        if not uid or not self.settings.codex_path.exists():
            return {"error": "No game data yet."}
        owned = None
        inv = self.inventory_or_none("owned-only build") if owned_only else None
        if inv:
            owned = {u: max(m.get("ranks") or [0]) for u, m in inv.mods.items()}
        with Codex(self.settings.codex_path) as codex:
            try:
                b = suggest(
                    codex.conn,
                    uid,
                    target=target,
                    owned=owned,
                    stacks=stacks,
                    level=level,
                    stripped=stripped,
                    combo=combo,
                    extra_status=extra_status,
                    attack=attack,
                    arcane=arcane or None,
                    aim=aim,
                    riven=riven,
                    riven_drain=riven_drain,
                    incarnon=incarnon,
                    perks=perks,
                )
            except NotAGun as exc:
                return {"error": str(exc)}
            tr = self._translator(codex.conn)
            if tr:  # mod and weapon names in the chosen language
                for m in b["mods"]:
                    m["name"] = tr.by_id(m["id"], m["name"])
                if b.get("upgrade"):
                    b["upgrade"]["name"] = tr.by_name(b["upgrade"]["name"])
                if b.get("arcane"):
                    b["arcane"]["label"] = tr.by_id(b["arcane"]["id"], b["arcane"]["name"])
                for o in b.get("arcane_options") or []:
                    o["label"] = tr.by_name(o["name"])
        return b

    def frame_build_for(
        self,
        uid: str,
        *,
        abilities: list[int] | None,
        survivability: str,
        owned_only: bool,
        augments: list[str] | None = None,
        shards: str = "none",
        arcanes: list[str] | None = None,
    ) -> dict:
        """A suggested mod build for one Warframe (builds.frames)."""
        from ..builds.frames import NotAFrame, suggest_frame
        from ..codex import Codex

        if not uid or not self.settings.codex_path.exists():
            return {"error": "No game data yet."}
        owned = owned_shards = None
        inv = self.inventory_or_none("owned-only build") if owned_only else None
        if inv:
            owned = {u: max(m.get("ranks") or [0]) for u, m in inv.mods.items()}
            owned_shards = {u: n for u, n in inv.misc.items() if "/NarmerSorties/ArchonCrystal" in u}
        with Codex(self.settings.codex_path) as codex:
            try:
                b = suggest_frame(
                    codex.conn,
                    uid,
                    abilities=abilities,
                    survivability=survivability,
                    owned=owned,
                    augments=augments,
                    shards=shards,
                    owned_shards=owned_shards,
                    arcanes=arcanes,
                )
            except NotAFrame as exc:
                return {"error": str(exc)}
            tr = self._translator(codex.conn)
            if tr:
                for m in b["mods"]:
                    m["name"] = tr.by_id(m["id"], m["name"])
        return b

    def set_names_lang(self, lang: str) -> dict:
        """Show item names in ``lang`` in the app and exports. Downloads its names once."""
        from ..codex.languages import LANGUAGES, load_names
        from ..http import CachedClient

        if lang not in LANGUAGES:
            return {"error": f"Unknown language {lang!r}."}
        if lang != "en":
            client = CachedClient(self.settings.cache_dir)
            try:
                names = load_names(self.settings.home, lang, client)
            finally:
                client.close()
            if not names:
                return {
                    "error": f"Could not download the {LANGUAGES[lang][0]} item names. Check your connection."
                }
        self.save_prefs(json.dumps({"settings": {"names_lang": lang}}).encode())
        with self.lock:
            self.cache = None  # build again with the new names
        self._live = None
        return self.build(force=True)

    def reward_status(self) -> dict:
        from ..codex.languages import LANGUAGES

        return {
            **self.rewards.status(),
            "hotkey": self.hotkey.describe(),
            "languages": [[code, label] for code, (label, _) in LANGUAGES.items()],
        }

    # -- freshness -------------------------------------------------------------------
    def profile_age_hours(self) -> float | None:
        """How old the newest profile snapshot is, from its file name (UTC), or None."""
        checked = self.profile_checked()
        latest = self._latest_snapshot()
        taken = None
        if latest:
            try:
                taken = datetime.strptime(latest.stem, "%Y-%m-%dT%H%M%SZ").replace(tzinfo=UTC)
            except ValueError:
                taken = None
        newest = max((t for t in (taken, checked) if t is not None), default=None)
        return None if newest is None else (datetime.now(UTC) - newest).total_seconds() / 3600

    def profile_checked(self) -> datetime | None:
        """When the profile was last fetched, changed or not."""
        from ..account.sync import profile_checked_path

        try:
            return datetime.fromtimestamp(profile_checked_path(self.settings).stat().st_mtime, tz=UTC)
        except OSError:
            return None

    def refresh_on_open(self) -> None:
        """Warm the cache, and fetch the profile again when it is more than a day old.

        A player coming back after a long break should see where they are now, not where
        they were. Failures (offline) are only logged: the app works with what it has.
        """
        age = self.profile_age_hours()
        if self.settings.account_id and age is not None and age > PROFILE_REFRESH_HOURS:
            self.status = "Fetching your latest profile…"
            try:
                self.sync()
                return
            except Exception as exc:  # noqa: BLE001
                log.info("profile refresh on open failed: %s", exc)
            finally:
                self.status = ""
        self.build()

    def check_for_update(self) -> dict:
        """Is a newer OpenWarframe released? Asks GitHub at most once a day; can be turned off."""
        from .. import __version__
        from ..http import CachedClient

        if self.get_prefs().get("settings", {}).get("check_updates") is False:
            return {"current": __version__, "disabled": True}
        if self.update_info is not None:
            return self.update_info
        client = CachedClient(self.settings.cache_dir, timeout=8, retries=1)
        try:
            rel = client.get_json(RELEASES_API, max_age=24 * 3600)
        except Exception as exc:  # noqa: BLE001 - offline: just don't show anything
            log.info("update check failed: %s", exc)
            return {"current": __version__, "error": True}
        finally:
            client.close()
        from .updater import install_kind, pick_asset

        tag = str(rel.get("tag_name") or "")
        kind = install_kind()
        info = {
            "current": __version__,
            "latest": tag.lstrip("v"),
            "newer": _version_tuple(tag) > _version_tuple(__version__),
            "url": rel.get("html_url") or "https://github.com/AES256Afro/OpenWarframe/releases/latest",
            "kind": kind,
            # the app can download and install this release itself
            "can_install": bool(pick_asset(rel, kind)),
        }
        self.release = rel
        self.update_info = info
        return info

    def install_update(self) -> dict:
        """Download the newer release for this install, start installing it, then quit.

        The installer (or the swap script) starts the new version when it is done.
        """
        from .updater import UpdateError, download, launch

        info = self.check_for_update()
        if not info.get("newer"):
            return {"error": "You already have the newest version."}
        rel = self.release
        if not rel or not info.get("can_install"):
            from .updater import SOURCE_HINT

            return {
                "error": SOURCE_HINT
                if info.get("kind") == "source"
                else "Download it from the release page.",
                "url": info.get("url"),
            }
        with self.lock:
            if self.updating:
                return {"error": "An update is already being installed."}
            self.updating = True
        log.info("installing update %s (%s install)", info.get("latest"), info["kind"])
        try:
            file = download(rel, info["kind"], self.settings.home / "updates")
            launch(info["kind"], file)
        except Exception as exc:  # noqa: BLE001 - any failure must let the player try again
            self.updating = False
            log.warning("update failed", exc_info=not isinstance(exc, UpdateError))
            msg = str(exc) if isinstance(exc, UpdateError) else friendly_error(exc, "install the update")
            return {"error": msg, "url": info.get("url")}
        threading.Timer(1.5, self._quit_for_update).start()
        return {"ok": True, "latest": info["latest"]}

    def _quit_for_update(self) -> None:
        """Quit at once so the installer can replace our files (the lock file goes too)."""
        lock = self.settings.home / "app.lock"
        try:
            if json.loads(lock.read_text(encoding="utf-8")).get("pid") == os.getpid():
                lock.unlink()
        except (OSError, ValueError):
            pass
        os._exit(0)

    def export(self, body: bytes) -> dict:
        """Write the account exports (Excel, dashboard, guide...) like `openwarframe export`."""
        from ..account.store import SnapshotStore
        from ..account.sync import reparse, with_inventory_standing
        from ..codex import Codex
        from ..exports import run_exports
        from ..exports.extras import export_folder, gather_extras
        from ..report import build_report

        req = json.loads(body.decode("utf-8") or "{}")
        formats = [str(f) for f in req.get("formats") or ["xlsx", "dashboard", "guide", "json", "csv"]]
        s = self.settings
        inv = self.inventory_or_none("export")
        store = SnapshotStore(s.snapshots_dir)
        snap = store.load("latest")
        with Codex(s.codex_path) as codex:
            parsed, _ = with_inventory_standing(reparse(snap, codex), inv, codex)
            report = build_report(parsed, codex, inventory=inv)
            extras = gather_extras(s, store, parsed, codex)
            tr = self._translator(codex.conn)
        folder = export_folder(s, snap, share=False)
        results = run_exports(
            report,
            folder,
            formats,
            guide_pdf=bool(req.get("pdf", True)),
            guide_docx=True,
            extras=extras,
            translator=tr,
        )
        with contextlib.suppress(OSError):
            atomic_write_text(s.exports_dir / "LATEST.txt", str(folder.resolve()) + "\n")
        return {
            "folder": str(folder),
            "files": [{"format": r.format, "path": str(r.path), "detail": r.detail} for r in results],
        }

    def open_folder(self, body: bytes) -> dict:
        """Show an export folder in Finder or Explorer. Only folders under the exports folder."""
        req = json.loads(body.decode("utf-8") or "{}")
        target = Path(str(req.get("folder", ""))).resolve()
        root = self.settings.exports_dir.resolve()
        if root not in (target, *target.parents) or not target.is_dir():
            raise ValueError("Only export folders can be opened.")
        if sys.platform == "win32":
            os.startfile(target)  # noqa: S606
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(target)])  # noqa: S603
        return {"ok": True}

    @property
    def session_ok(self) -> bool:
        return bool(self.settings.extra.get("session_reader_ok"))

    def grab(self, accept: bool) -> dict:
        """Read the game session and download the inventory. Needs consent once.

        On first run (no account set) the account ID the game is signed in to is saved and
        the profile is fetched too, so one click sets everything up.
        """
        from ..config import save_settings
        from ..sources.account import session

        if not session.SUPPORTED:
            raise session.SessionError(session.UNSUPPORTED_TEXT)
        if not self.session_ok:
            if not accept:
                return {"needs_consent": True, "risk": session.RISK_TEXT}
            self.settings.extra["session_reader_ok"] = True
            save_settings(self.settings)
            log.info("consent given to read the game session")
        log.info("reading the game session to download the inventory")
        account, data = session.grab_session(self.settings.account_id)
        if not self.settings.account_id:
            # set the account first: the inventory is stored in that account's folder
            self.settings.account_id = account
            save_settings(self.settings)
        self._store_inventory(data)
        if not self._has_snapshot():
            return self.sync()
        return self.build(force=True)

    def game_running(self) -> bool | None:
        """Whether Warframe is running here, or None where the inventory reader can't work.

        The page asks every 30 seconds; the answer is kept for 20 so several open windows
        do not each start a process listing.
        """
        from ..sources.account import session

        if not (session.SUPPORTED and (self.settings.platform or "pc") == "pc"):
            return None
        at, value = self._game_running
        if time.monotonic() - at > GAME_RUNNING_MAX_AGE:
            value = session.find_game_pid() is not None
            self._game_running = (time.monotonic(), value)
        return value

    def _has_snapshot(self) -> bool:
        d = self.settings.snapshots_dir
        return d.exists() and any(d.glob("*.json"))

    def set_account(self, body: bytes) -> dict:
        """Save an account ID typed into the app, then fetch that profile."""
        from ..config import save_settings
        from ..sources.account.profile import HOSTS, ProfileError, validate_account_id

        req = json.loads(body.decode("utf-8") or "{}")
        platform = str(req.get("platform") or "pc")
        if platform not in HOSTS:
            raise ValueError(f"Unknown platform {platform!r}.")
        try:
            account = validate_account_id(str(req.get("id", "")))
        except ProfileError:
            raise ValueError(
                "That is not an account ID. It is 24 characters long, using only digits and the letters a to f."
            ) from None
        # fetch the new profile before saving anything: a typo or a network error leaves the
        # current account as it was. Each account keeps its own snapshots and inventory.
        from dataclasses import replace

        from ..account.sync import sync_profile

        sync_profile(replace(self.settings, account_id=account, platform=platform))
        self.settings.account_id, self.settings.platform = account, platform
        save_settings(self.settings)
        # an inventory loaded before the account was set sits in the data folder: move it in
        from ..config import migrate_to_account_folders

        migrate_to_account_folders(self.settings)
        return self.build(force=True)

    def live(self, force: bool = False) -> dict:
        """World state matched against the account (cached about LIVE_MAX_AGE seconds).

        Built again sooner when the account data or the game log changes, so "you are
        here" follows the game without a minute's delay.
        """
        from ..codex import Codex
        from ..http import CachedClient
        from ..live.eelog import default_log_path
        from .live import build_live

        data = self.build()
        if "error" in data:
            return data
        try:
            st = default_log_path().stat()
            log_stamp = (st.st_mtime_ns, st.st_size)
        except (OSError, RuntimeError):
            log_stamp = None
        key = (id(data), self.cache_fp, log_stamp)
        cached = self._live
        if not force and cached and cached[0] == key and time.monotonic() - cached[1] < LIVE_MAX_AGE:
            return cached[2]
        codex = Codex(self.settings.codex_path)
        client = CachedClient(self.settings.cache_dir)
        try:
            answer = build_live(codex.conn, data, client)
            tr = self._translator(codex.conn)
            if tr:
                tr.strings(answer)
        finally:
            client.close()
            codex.close()
        self._live = (key, time.monotonic(), answer)
        return answer

    def inventory_or_none(self, purpose: str):
        """The saved inventory, or None when there is none or it can't be read (logged, not raised).

        Callers that can work without it (owned-only filters, "you have" marks, exports) use
        this; ``build`` reports an unreadable inventory to the player itself.
        """
        from ..inventory import load_inventory

        if not self.inventory_path.exists():
            return None
        try:
            return load_inventory(self.inventory_path)
        except Exception as exc:  # noqa: BLE001 - the feature carries on without it
            log.warning("inventory unreadable, %s goes on without it: %s", purpose, exc)
            return None

    @property
    def prefs_path(self) -> Path:
        return self.settings.home / "app-prefs.json"

    def get_prefs(self) -> dict:
        """Saved goals, ticks and settings, each the right type even if the file was damaged."""
        path = self.prefs_path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except OSError as exc:
            log.warning("app-prefs.json could not be read: %s", exc)
            return {}
        except ValueError as exc:
            self._keep_bad_prefs(f"it is not valid JSON ({exc})")
            return {}
        if not isinstance(data, dict):
            self._keep_bad_prefs("it does not hold an object")
            return {}
        shapes = {"goals": list, "checks": dict, "settings": dict, "skipped": dict, "views": dict}
        wrong = [k for k in shapes if k in data and not isinstance(data[k], shapes[k])]
        if wrong:
            # the next save would drop these keys for good, so keep the whole file first
            self._keep_bad_prefs(f"{', '.join(wrong)} had the wrong type", copy=True)
        return {k: v for k, v in data.items() if k not in shapes or isinstance(v, shapes[k])}

    def _keep_bad_prefs(self, why: str, *, copy: bool = False) -> None:
        """Set a damaged prefs file aside so goals and ticks in it can still be recovered by hand."""
        path = self.prefs_path
        bad = path.with_name(f"app-prefs.bad-{time.strftime('%Y%m%d-%H%M%S')}.json")
        try:
            if copy:
                if not any(path.parent.glob("app-prefs.bad-*.json")):  # once, not on every read
                    shutil.copyfile(path, bad)
                else:
                    return
            else:
                path.replace(bad)
        except OSError as exc:
            log.warning("app-prefs.json is damaged (%s) and could not be set aside: %s", why, exc)
            return
        log.warning("app-prefs.json is damaged (%s); kept it as %s and started fresh", why, bad.name)

    def save_prefs(self, body: bytes, *, from_page: bool = False) -> dict:
        """Goals, checklist ticks and comfort settings, kept in the data folder.

        ``from_page``: the page's copy of the settings can be stale for the settings the server
        changes itself (reward watching, saving screens), so those are never taken from it.
        """
        data = json.loads(body.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError("preferences must be an object")
        if "settings" in data and not isinstance(data["settings"], dict):
            raise ValueError("settings must be an object")
        allowed = {
            k: data[k] for k in ("goals", "checks", "settings", "skipped", "views", "session") if k in data
        }
        if from_page and "settings" in allowed:
            allowed["settings"] = {k: v for k, v in allowed["settings"].items() if k not in SERVER_SETTINGS}
        with self.prefs_lock:  # read-merge-write must not interleave between request threads
            current = self.get_prefs()
            if isinstance(allowed.get("settings"), dict):
                # merge settings key by key: the page's copy may not know a setting the server
                # changed (reward watching, saving screens), and must not erase it
                allowed["settings"] = {**current.get("settings", {}), **allowed["settings"]}
            merged = {**current, **allowed}
            atomic_write_text(self.prefs_path, json.dumps(merged))
        return merged

    def forget_consent(self) -> dict:
        """Take back permission to read the game session; the next grab asks again."""
        from ..config import save_settings

        if self.settings.extra.pop("session_reader_ok", None) is not None:
            save_settings(self.settings)
            log.info("consent to read the game session taken back")
        return {"ok": True, "session_ok": False}

    def mysteries(self, change: dict | None = None) -> dict:
        """The Fornax Informer cases with the clues the game log shows you have.

        ``change`` marks one clue by hand: {"case": id, "clue": n, "found": true|false|null}.
        """
        from ..guide.mysteries import build_mysteries, load_mysteries, people
        from ..live.clues import ClueWatcher, apply_events, load_ledger, save_ledger, set_by_hand

        try:
            from ..guide.kb import kb_dir

            kb = load_mysteries(kb_dir())
        except FileNotFoundError:
            kb = {}
        if not kb.get("cases"):
            return {"available": False}
        if self.clue_watcher is None:
            self.clue_watcher = ClueWatcher([c["flag"] for c in kb["cases"]])
        watcher = self.clue_watcher
        path = self.settings.account_dir / "clues.json"
        info: dict = {"found": False}
        with watcher.lock:
            try:
                events = watcher.poll()
                st = watcher.log_path().stat()
                age = time.time() - st.st_mtime
                # the game writes to its log many times a minute while it runs
                info = {"found": True, "age_min": round(age / 60, 1), "live": age < 120}
            except (OSError, RuntimeError) as exc:
                log.info("EE.log not readable for clues: %s", exc)
                events = []
            ledger = load_ledger(path)
            changed = apply_events(ledger, events, people(kb))
            if change:
                case = next((c for c in kb["cases"] if c["id"] == change.get("case")), None)
                n = change.get("clue")
                if case is None or not isinstance(n, int) or not 1 <= n <= int(case["clues"]):
                    raise ValueError("no such clue")
                found = change.get("found")
                set_by_hand(ledger, case["flag"], n, None if found is None else bool(found))
                changed = True
            if changed:
                save_ledger(path, ledger)
            here, here_at = watcher.parser.place, watcher.parser.place_at
        return build_mysteries(kb, ledger, here=here, here_at=here_at, log=info)

    def sync(self) -> dict:
        from ..account.sync import sync_profile

        snapshot, _, written = sync_profile(self.settings)
        data = self.build(force=True)
        if written or not isinstance(data.get("meta"), dict):
            return data
        # the shared cache must not keep this one-off message: add it to a copy
        read = snapshot.taken_at.astimezone().strftime("%H:%M")
        note = (
            f"Your profile has not changed since {read}. DE updates the public profile at most every "
            "10 minutes; Get inventory from game shows ranks and daily limits right away."
        )
        return {**data, "meta": {**data["meta"], "sync_note": note}}

    def _store_inventory(self, data) -> None:
        from ..inventory import parse_inventory, unwrap

        data = unwrap(data)
        parse_inventory(data)  # validates
        atomic_write_text(self.inventory_path, json.dumps(data))

    def save_inventory(self, body: bytes) -> dict:
        self._store_inventory(json.loads(body.decode("utf-8-sig")))
        return self.build(force=True)


def _perks(v: str) -> dict[int, str]:
    """ "2:Daring Reverie|4:Critical Parallel" -> {2: "Daring Reverie", 4: "Critical Parallel"}."""
    out = {}
    for part in v[:600].split("|"):
        tier, _, name = part.partition(":")
        if tier.strip().isdigit() and name.strip():
            out[int(tier)] = name.strip()[:80]
    return out


def _float(v: str, default: float) -> float:
    try:
        return float(v)
    except ValueError:
        return default


def _accepts_gzip(header: str | None) -> bool:
    """Accept-Encoding lists gzip, and not with q=0."""
    for part in (header or "").lower().split(","):
        name, _, params = part.strip().partition(";")
        if name.strip() in ("gzip", "*"):
            q = params.strip().removeprefix("q=")
            try:
                return float(q) > 0 if params.strip().startswith("q=") else True
            except ValueError:
                return True
    return False


def _version_tuple(v: str) -> tuple[int, ...]:
    """'v0.5.1' -> (0, 5, 1); anything unreadable sorts as oldest."""
    parts = re.findall(r"\d+", v)
    return tuple(int(p) for p in parts[:3]) if parts else ()


INCLUDE_RE = re.compile(r"^(?:/\*@include (\S+)\*/|//@include (\S+))$", re.M)


@functools.cache
def page_source(name: str = "static/index.html") -> str:
    """The page with its parts filled in.

    ``index.html`` is a shell: its style and script live in ``static/page/`` (one file per area),
    and each ``/*@include page/x.css*/`` or ``//@include page/x.js`` line is replaced by that
    file. The result is one self-contained page with a single script scope, as before the split.
    """
    base = resources.files("openwarframe.app").joinpath(name)
    folder = resources.files("openwarframe.app").joinpath(name.rsplit("/", 1)[0])

    def part(m: re.Match) -> str:
        return folder.joinpath(m.group(1) or m.group(2)).read_text(encoding="utf-8").removesuffix("\n")

    return INCLUDE_RE.sub(part, base.read_text(encoding="utf-8"))


def _page(name: str = "static/index.html", *, nonce: str = "", token: str = "") -> bytes:
    """The assembled page; with a nonce its scripts carry it, with a token the page knows it."""
    text = page_source(name)
    if nonce:
        text = text.replace("<script>", f'<script nonce="{nonce}">')
    if token:
        text = text.replace("<head>", f'<head>\n<meta name="openwarframe-token" content="{token}">', 1)
    return text.encode("utf-8")


REFUSAL_LOG_GAP = 60.0  # seconds; a page hammering the server must not flood the log
_last_refusal: dict[str, float] = {}


def _refused(kind: str, value: str | None, path: str) -> None:
    """Note a refused request (another site or a rebinding page knocking), at most once a minute."""
    now = time.monotonic()
    if now - _last_refusal.get(kind, -REFUSAL_LOG_GAP) < REFUSAL_LOG_GAP:
        return
    _last_refusal[kind] = now
    log.warning("refused a request with %s %r for %s", kind, (value or "")[:100], path.split("?", 1)[0][:100])


def make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # keep the console quiet
            log.debug(fmt, *args)

        def _send(self, code: int, body: bytes, ctype: str, *, nonce: str = "") -> None:
            gz = len(body) > GZIP_MIN and _accepts_gzip(self.headers.get("Accept-Encoding"))
            if gz:
                body = gzip.compress(body, compresslevel=5)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if gz:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("Cache-Control", "no-store")
            for k, v in SECURITY_HEADERS.items():
                if nonce and k == "Content-Security-Policy":
                    v = CSP.format(nonce=f" 'nonce-{nonce}'")
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

        def _stream(self, events) -> None:
            """One JSON object a line, sent as it comes. No length is known, so closing the
            connection ends it (this server speaks HTTP/1.0)."""
            self.close_connection = True
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                for k, v in SECURITY_HEADERS.items():
                    self.send_header(k, v)
                self.end_headers()
                for e in events:
                    self.wfile.write(json.dumps(e).encode("utf-8") + b"\n")
            except OSError:
                log.debug("the page stopped reading %s", self.path)
            finally:
                events.close()

        def _host_ok(self) -> bool:
            """Only answer requests addressed to this server by name.

            A web page can point its own hostname at 127.0.0.1 (DNS rebinding) and then read
            responses as if they were its own; such requests carry that page's hostname.
            """
            port = self.server.server_port
            if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return True
            _refused("host", self.headers.get("Host"), self.path)
            self.close_connection = True
            self._send(403, b"forbidden", "text/plain")
            return False

        def _serve_page(self, name: str) -> None:
            nonce = secrets.token_urlsafe(16)
            body = _page(name, nonce=nonce, token=state.token)
            self._send(200, body, "text/html; charset=utf-8", nonce=nonce)

        def _token_ok(self) -> bool:
            """Changes must come from the page this server served (it alone knows the token)."""
            if secrets.compare_digest(self.headers.get(TOKEN_HEADER) or "", state.token):
                return True
            _refused("token", "missing" if not self.headers.get(TOKEN_HEADER) else "wrong", self.path)
            self._json({"error": "forbidden"}, 403)
            return False

        def _origin_ok(self) -> bool:
            """Refuse requests sent by another web page (it would carry that page's Origin)."""
            origin = self.headers.get("Origin")
            if origin in (None, f"http://127.0.0.1:{self.server.server_port}"):
                return True
            _refused("origin", origin, self.path)
            self._json({"error": "forbidden"}, 403)
            return False

        def do_GET(self):  # noqa: N802
            if not self._host_ok():
                return
            state.last_ping = time.monotonic()
            if self.path in ("/", "/index.html"):
                self._serve_page("static/index.html")
            elif self.path == "/api/data":
                try:
                    data = state.build()
                    caps = state.capabilities()
                    if isinstance(data.get("meta"), dict):
                        checked = state.profile_checked()
                        extra = {
                            "session_ok": state.session_ok,
                            "caps": caps,
                            "codex_warning": state.codex_warning,
                            "profile_checked": checked.isoformat() if checked else None,
                        }
                        # the cached data is shared between request threads: add to a copy, and
                        # serialise under the lock that price lookups take to write prices into it
                        with state.lock:
                            body = json.dumps({**data, "meta": {**data["meta"], **extra}})
                    else:  # the setup screen needs to know what works here too
                        body = json.dumps({**data, "caps": caps})
                    self._send(200, body.encode("utf-8"), "application/json; charset=utf-8")
                except Exception as exc:  # noqa: BLE001 - show the real problem instead of a dropped connection
                    log.exception("building app data failed")
                    self._json({"error": friendly_error(exc, "load your data"), "can_update": True})
            elif self.path == "/api/status":
                self._json({"status": state.status})
            elif self.path.split("?", 1)[0] == "/api/live":
                try:
                    self._json(state.live(force="force=1" in self.path))
                except Exception as exc:  # noqa: BLE001 - network trouble is shown in the app
                    log.warning("live data failed: %s", exc)
                    self._json({"error": friendly_error(exc, "load the world state")})
            elif self.path == "/api/prefs":
                self._json(state.get_prefs())
            elif self.path == "/api/mysteries":
                try:
                    self._json(state.mysteries())
                except Exception as exc:  # noqa: BLE001 - shown on the Mysteries page
                    log.exception("mysteries failed")
                    self._json({"available": False, "error": f"Could not read the clues: {exc}"})
            elif self.path == "/api/ask":
                from .ask import ask_for

                try:
                    self._json(ask_for(state).status())
                except Exception as exc:  # noqa: BLE001 - shown on the Ask page
                    log.exception("looking for local models failed")
                    self._json({"error": friendly_error(exc, "look for local models")})
            elif self.path == "/api/ask/cloud":
                if not self._origin_ok():
                    return
                from .ask import ask_for

                try:
                    self._json(ask_for(state).cloud.status())
                except Exception as exc:  # noqa: BLE001 - shown on the Ask page
                    log.exception("listing cloud models failed")
                    self._json({"error": friendly_error(exc, "list the cloud models")})
            elif urlsplit(self.path).path == "/api/frame-build":
                if not self._origin_ok():
                    return
                q = parse_qs(urlsplit(self.path).query)
                keys = [int(k) for k in (q.get("abilities") or [""])[0].split(",") if k.strip().isdigit()]
                try:
                    self._json(
                        state.frame_build_for(
                            (q.get("id") or [""])[0],
                            abilities=keys or None,
                            survivability=(q.get("surv") or ["some"])[0],
                            owned_only=(q.get("owned") or ["0"])[0] == "1",
                            augments=[a for a in (q.get("augments") or [""])[0].split(",") if a],
                            shards=(q.get("shards") or ["none"])[0],
                            arcanes=[a for a in (q.get("arcanes") or [""])[0].split(",") if a],
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - shown in the item details
                    log.exception("frame build failed")
                    self._json({"error": f"Could not work out a build: {exc}"})
            elif urlsplit(self.path).path == "/api/build":
                if not self._origin_ok():
                    return
                q = parse_qs(urlsplit(self.path).query)
                try:
                    self._json(
                        state.build_for(
                            (q.get("id") or [""])[0],
                            target=(q.get("target") or ["none"])[0],
                            owned_only=(q.get("owned") or ["0"])[0] == "1",
                            stacks=(q.get("stacks") or ["1"])[0] == "1",
                            level=(q.get("level") or ["sp"])[0],
                            stripped=(q.get("stripped") or ["0"])[0] == "1",
                            combo=_float((q.get("combo") or ["12"])[0], 12.0),
                            extra_status=_float((q.get("xstatus") or ["0"])[0], 0.0),
                            attack="heavy" if (q.get("attack") or [""])[0] == "heavy" else "normal",
                            arcane=(q.get("arcane") or [""])[0][:120] or None,
                            aim="head" if (q.get("aim") or [""])[0] == "head" else "body",
                            riven=(q.get("riven") or [""])[0][:400],
                            riven_drain=int(_float((q.get("rdrain") or ["18"])[0], 18.0)),
                            incarnon=(q.get("incarnon") or [""])[0] or None,
                            perks=_perks((q.get("perks") or [""])[0]),
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - shown in the item details
                    log.exception("build failed")
                    self._json({"error": f"Could not work out a build: {exc}"})
            elif urlsplit(self.path).path.startswith("/api/workbench/"):
                if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{self.server.server_port}"):
                    self._json({"error": "forbidden"}, 403)
                    return
                from .workbench import handle_get as workbench_get

                try:
                    self._json(
                        workbench_get(state, urlsplit(self.path).path, parse_qs(urlsplit(self.path).query))
                    )
                except Exception as exc:  # noqa: BLE001 - shown in the build workbench
                    log.exception("workbench failed")
                    self._json({"error": f"Could not work that out: {exc}"})
            elif self.path == "/api/reward":
                self._json(state.reward_status())
            elif self.path == "/mini":
                self._serve_page("static/mini.html")
            elif self.path == "/api/update":
                self._json(state.check_for_update())
            elif self.path == "/api/version":
                self._json({"version": repr(state._fingerprint()), "game_running": state.game_running()})
            elif self.path == "/api/ping":
                self._json({"ok": True})
            elif urlsplit(self.path).path == "/api/howto":
                # ?id=<uniqueName, URL-encoded> -> how to get it (sources, parts, notes)
                if not self._origin_ok():
                    return
                uid = (parse_qs(urlsplit(self.path).query).get("id") or [""])[0]
                try:
                    self._json(state.how_to_get(uid))
                except Exception as exc:  # noqa: BLE001
                    log.exception("how to get %s failed", uid)
                    self._json({"error": f"Could not look that up: {exc}"})
            elif urlsplit(self.path).path == "/api/names":
                # ?ids=a,b,c (each id URL-encoded) -> {id: display name}
                if not self._origin_ok():
                    return
                query = parse_qs(urlsplit(self.path).query)
                ids = [i.strip() for v in query.get("ids", []) for i in v.split(",")]
                try:
                    self._json(state.names(ids))
                except Exception as exc:  # noqa: BLE001
                    log.warning("name lookup failed: %s", exc)
                    self._json({"error": friendly_error(exc, "look up names")})
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):  # noqa: N802
            if not self._host_ok():
                return
            state.last_ping = time.monotonic()
            if not self._origin_ok():
                return
            raw_length = (self.headers.get("Content-Length") or "0").strip()
            if not raw_length.isdigit():
                self.close_connection = True
                self._json({"error": "bad request"}, 400)
                return
            length = int(raw_length)
            if length > MAX_BODY:
                self.close_connection = True
                self._json({"error": "That file is too large to be a Warframe inventory."}, 413)
                return
            if not self._token_ok():
                self.close_connection = True  # the body was not read
                return
            body = self.rfile.read(length) if length else b""
            try:
                if self.path.startswith("/api/workbench/"):
                    from .workbench import handle_post as workbench_post

                    self._json(workbench_post(state, self.path, body))
                elif self.path == "/api/ask":
                    from .ask import ask_for

                    self._stream(ask_for(state).answer(body))
                elif self.path == "/api/ask/key":
                    from .ask import ask_for

                    self._json(ask_for(state).cloud.change_key(body))
                elif self.path == "/api/sync":
                    self._json(state.sync())
                elif self.path == "/api/inventory":
                    self._json(state.save_inventory(body))
                elif self.path == "/api/inventory/grab":
                    req = json.loads(body.decode("utf-8") or "{}")
                    self._json(state.grab(bool(req.get("accept"))))
                elif self.path == "/api/prices":
                    req = json.loads(body.decode("utf-8") or "[]")
                    if isinstance(req, list):
                        req = {"ids": req, "kind": "relics"}
                    ids = [str(i) for i in req.get("ids", [])]
                    stats: dict = {}
                    prices = state.fetch_prices(ids, kind=str(req.get("kind", "relics")), stats=stats)
                    # ids are game paths starting with "/", so these keys never clash with one
                    self._json({**prices, **stats})
                elif self.path == "/api/prefs":
                    self._json(state.save_prefs(body, from_page=True))
                elif self.path == "/api/mysteries":
                    req = json.loads(body.decode("utf-8") or "{}")
                    if not isinstance(req, dict):
                        raise ValueError("expected an object")
                    self._json(state.mysteries(change=req))
                elif self.path == "/api/reward/watch":
                    req = json.loads(body.decode("utf-8") or "{}")
                    on = bool(req.get("on"))
                    state.save_prefs(json.dumps({"settings": {"reward_watch": on}}).encode())
                    self._json(state.rewards.start() if on else state.rewards.stop())
                elif self.path == "/api/reward/recordings":
                    req = json.loads(body.decode("utf-8") or "{}")
                    on = bool(req.get("on"))
                    state.save_prefs(json.dumps({"settings": {"save_recordings": on}}).encode())
                    self._json(state.rewards.set_recording(on))
                elif self.path == "/api/reward/capture":
                    state.rewards.capture_now("button")
                    self._json(state.reward_status())
                elif self.path == "/api/names":
                    req = json.loads(body.decode("utf-8") or "{}")
                    self._json(state.set_names_lang(str(req.get("lang") or "en")))
                elif self.path == "/api/reward/language":
                    req = json.loads(body.decode("utf-8") or "{}")
                    self._json(state.set_game_language(str(req.get("lang") or "en")))
                elif self.path == "/api/reward/hotkey":
                    req = json.loads(body.decode("utf-8") or "{}")
                    key = req.get("key")
                    key = str(key)[:40] if key else ""
                    state.save_prefs(json.dumps({"settings": {"capture_hotkey": key}}).encode())
                    state.apply_hotkey()
                    self._json(state.reward_status())
                elif self.path == "/api/reward/demo":
                    self._json(state.rewards.demo())
                elif self.path == "/api/reward/popout":
                    if state.windows is not None:
                        state.windows.open_popout()
                    else:
                        _open_popout(f"http://127.0.0.1:{self.server.server_port}/mini", state.settings)
                    self._json({"ok": True})
                elif self.path == "/api/raise":
                    # a second launch asks the running app to show its window
                    self._json({"native": bool(state.windows and state.windows.raise_main())})
                elif self.path == "/api/account":
                    self._json(state.set_account(body))
                elif self.path == "/api/codex/update":
                    from ..codex import update_codex

                    try:
                        with state.lock:
                            update_codex(state.settings)
                    except Exception as exc:  # noqa: BLE001 - the old database is untouched
                        log.warning("game data update failed", exc_info=True)
                        self._json(
                            {
                                "error": friendly_error(exc, "download game data")
                                + " Your current data is unchanged.",
                                "kept_data": True,
                            },  # fmt: skip
                            400,
                        )
                        return
                    try:  # names are a bonus: never fail the update
                        state.refresh_names()
                    except Exception as exc:  # noqa: BLE001
                        log.warning("item names were not refreshed after the data update: %s", exc)
                    self._json(state.build(force=True))
                elif self.path == "/api/update/install":
                    self._json(state.install_update())
                elif self.path == "/api/export":
                    self._json(state.export(body))
                elif self.path == "/api/open-folder":
                    self._json(state.open_folder(body))
                elif self.path == "/api/consent/forget":
                    self._json(state.forget_consent())
                elif self.path == "/api/inventory/clear":
                    if state.inventory_path.exists():
                        state.inventory_path.unlink()
                    self._json(state.build(force=True))
                else:
                    self._json({"error": "not found"}, 404)
            except Exception as exc:  # noqa: BLE001 - shown to the user in the app
                log.warning("%s failed", self.path, exc_info=True)
                self._json({"error": friendly_error(exc)}, 400)

    return Handler


class AppServer(ThreadingHTTPServer):
    """The app's HTTP server. Errors a handler did not catch go to the log file.

    The windowed build has no console, so the default (print to stderr) loses them.
    """

    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        log.exception("request from %s failed", client_address[0] if client_address else "?")


def friendly_error(exc: BaseException, action: str = "") -> str:
    """A message for the player that says what went wrong and what to do next.

    The raw exception still goes to the log; this is what the page shows.
    """
    import httpx

    from .updater import UpdateError

    doing = f"Could not {action}" if action else "That didn't work"
    if isinstance(exc, UpdateError):
        return str(exc)
    if isinstance(exc, json.JSONDecodeError):
        return (
            "That file isn't readable JSON, so nothing was loaded. Use Get inventory in the app, "
            "or pick the inventory .json file again."
        )
    if isinstance(exc, httpx.TimeoutException):
        return f"{doing}: the server took too long to answer. Check your connection and try again."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 429:
            return f"{doing}: the server asked us to slow down. Wait a minute and try again."
        if code >= 500:
            return f"{doing}: the server had a problem ({code}). Try again later."
        return f"{doing}: the server refused the request ({code})."
    if isinstance(exc, httpx.HTTPError):
        return f"{doing}: no connection to the server. Check your internet connection and try again."
    if isinstance(exc, PermissionError):
        return (
            f"{doing}: Windows would not let OpenWarframe write a file ({exc.filename or 'in its data folder'}). "
            "Close other programs that may have it open, or check your antivirus, then try again."
        )
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
        return f"{doing}: the disk is full. Free up some space and try again."
    if isinstance(exc, ValueError | KeyError | TypeError):
        # our own validation messages are written for the player; Python's are not
        msg = str(exc)
        if msg and msg[:1].isupper() and msg.endswith((".", ")")):
            return msg
    text = str(exc) or type(exc).__name__
    return f"{doing}. The details are in the log file ({text})."


def _open_popout(url: str, settings: Settings) -> None:
    """Small always-on-top window that shows the latest reward pick."""
    from ..guide.documents import find_browser
    from .rewards import keep_on_top

    browser = find_browser()
    if not browser:
        webbrowser.open(url)
        return
    subprocess.Popen(  # noqa: S603
        [
            str(browser),
            f"--app={url}",
            f"--user-data-dir={settings.home / 'app-window'}",
            "--window-size=440,300",
            "--window-position=40,40",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    threading.Thread(target=keep_on_top, args=("OpenWarframe reward pick",), daemon=True).start()


def _open_window(url: str, settings: Settings) -> None:
    from ..guide.documents import find_browser

    browser = find_browser()
    if browser:
        profile = settings.home / "app-window"
        subprocess.Popen(  # noqa: S603
            [
                str(browser),
                f"--app={url}",
                f"--user-data-dir={profile}",
                "--window-size=1360,900",
                "--no-first-run",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        webbrowser.open(url)


def _running_instance(settings: Settings) -> int | None:
    """Port of an OpenWarframe server that is already running for this data folder."""
    import urllib.request

    lock = settings.home / "app.lock"
    try:
        port = int(json.loads(lock.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return port if r.status == 200 else None
    except OSError:
        return None


def _raise_running(port: int, settings: Settings) -> bool:
    """Ask a running app to bring its own window forward. False if it has none."""
    import urllib.request

    from .window import allow_other_process_to_focus

    allow_other_process_to_focus()
    try:  # the running app wrote its launch token into the lock file
        token = str(json.loads((settings.home / "app.lock").read_text(encoding="utf-8")).get("token") or "")
    except (OSError, ValueError, AttributeError):
        return False
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/raise", data=b"", method="POST", headers={TOKEN_HEADER: token}
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return bool(json.loads(r.read()).get("native"))
    except (OSError, ValueError):
        return False


def run_app(
    *,
    port: int = 0,
    open_window: bool = True,
    settings: Settings | None = None,
    native: bool | None = None,
) -> None:
    """Start the local server and open the app.

    ``native``: use OpenWarframe's own window (None = when available on this PC), otherwise
    a Chrome or Edge app window that stops the server a while after it is closed.
    """
    settings = settings or load_settings()
    existing = _running_instance(settings) if open_window and not port else None
    if existing:
        # a second double-click: show the app that is already running instead of starting another
        if not _raise_running(existing, settings):
            _open_window(f"http://127.0.0.1:{existing}/", settings)
        return
    state = AppState(settings)
    server = AppServer(("127.0.0.1", port), make_handler(state))
    url = f"http://127.0.0.1:{server.server_port}/"
    lock = settings.home / "app.lock"
    if open_window:
        with contextlib.suppress(OSError):
            info = {"port": server.server_port, "pid": os.getpid(), "token": state.token}
            atomic_write_text(lock, json.dumps(info))
    print(f"OpenWarframe is running at {url}  (close the window to stop)")
    if open_window:  # a headless server (tests, the CI smoke test) builds on first request instead
        threading.Thread(target=state.refresh_on_open, daemon=True).start()  # warm up, refresh old data
    if state.get_prefs().get("settings", {}).get("reward_watch"):
        state.rewards.start()
    if open_window:
        state.apply_hotkey()
    threading.Thread(target=server.serve_forever, name="app-server", daemon=True).start()
    try:
        if open_window and _use_native(native):
            if _run_native(url, state):
                return
            log.warning("own window failed to open; using a browser window instead")
        if open_window:
            _open_window(url, settings)
            # the browser window pings the server; stop a while after it is closed
            wall = time.time()
            while time.monotonic() - state.last_ping <= IDLE_SECONDS:
                time.sleep(5)
                now = time.time()
                if now - wall > 60:  # the computer slept: give the window time to ping again
                    state.last_ping = time.monotonic()
                wall = now
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        if open_window:
            try:
                if json.loads(lock.read_text(encoding="utf-8")).get("pid") == os.getpid():
                    lock.unlink()
            except (OSError, ValueError):
                pass


def _use_native(native: bool | None) -> bool:
    if native is False or os.environ.get("OPENWARFRAME_BROWSER_WINDOW"):
        return False
    from .window import available

    return available()


def _run_native(url: str, state: AppState) -> bool:
    """Run OpenWarframe's own window until it is closed. False if it could not open."""
    from .window import NativeWindows

    state.windows = NativeWindows(url, state.settings.home / "webview")
    try:
        state.windows.run()
    except Exception:  # noqa: BLE001 - fall back to the browser window
        log.exception("own window failed")
        state.windows = None
        return False
    return True
