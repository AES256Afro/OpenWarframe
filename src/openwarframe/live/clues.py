"""Fornax Informer clue pickups, accusations and case endings, read from EE.log.

The game logs a dialogue flag for each of these, and the level the player is in. Seen in
the owner's EE.log (game build 2026.12.18.12.51, read 2026-12-19)::

    0.069 Sys [Diag]: Current time: Sat Dec 19 08:52:36 2026 [UTC: Sat Dec 19 14:52:36 2026]
    2285.206 Sys [Info]: ===[ Game successfully connected to: /Lotus/Levels/Proc/TauFornax/DocksHub/APQA.lp ]===
    2303.006 Sys [Info]: Dialogue: Boolean Manifold1
    2303.106 Script [Error]: Failed to created child context for function , script: /Lotus/Scripts/TauFornax/TauCluePickup.lua
    5454.726 Script [Info]: EidolonMP.lua: EIDOLONMP: Level: /Lotus/Levels/Proc/TauFornax/CasinoToDocksNightWalk
    11557.622 Sys [Info]: Dialogue: Boolean Accuse
    11557.622 Sys [Info]: Dialogue: Boolean Lastbloom
    13034.496 Sys [Info]: Dialogue: Boolean DMLaryndeFinale

"Manifold1" is clue 1 of the case whose flag is Manifold (kb/tau/mysteries.yaml names the
flags). A Nightwalk, and the hub it leads into, log only the EIDOLONMP line; a mission or a
hub reached from the ship only the "connected to" line, so both mark where the player is.

The log only covers the current game session, so what it shows is merged into a record
per account (``clues.json``) that keeps every pickup across restarts.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..fsutil import atomic_write_text
from .eelog import LogTailer, default_log_path

log = logging.getLogger(__name__)

STAMP_RE = re.compile(r"^(?P<t>\d+\.\d+) ")
START_RE = re.compile(r"Current time: .*\[UTC: (?P<utc>[^\]]+)\]")
LEVEL_RE = re.compile(
    r"(?:Game successfully connected to: |EIDOLONMP: Level: )/Lotus/Levels/Proc/(?P<area>[^/\s]+)/(?P<level>[^/\s\]]+)"
)
HUB_RE = re.compile(r"^(?P<a>[A-Z][a-z]+)Hub\d*$")
ROUTE_RE = re.compile(r"^(?P<a>[A-Z][a-z]+)To(?P<b>[A-Z][a-z]+)(?P<kind>[A-Z]\w*?)\d*$")
ENDING_RE = re.compile(r"Dialogue: Boolean DM(?P<who>[A-Z][a-z]+)(?P<what>Finale|Ending[A-Z]?|Accused)\s*$")
ACCUSE_WINDOW = 2.0  # seconds: the case flag follows "Accuse" on the same log tick


@dataclass(frozen=True)
class Place:
    level: str  # "DocksHub", "CasinoToDocksNightWalk", "DocksToJunkyardSurvival"
    ends: tuple[str, ...]  # ("Docks",) for a hub, ("Casino", "Docks") for a route between hubs
    kind: str  # "hub" | "nightwalk" | "mission"


def place_of(level: str) -> Place | None:
    """A Tau level name as a hub or a route between two hubs; None for anything else."""
    if m := HUB_RE.match(level):
        return Place(level, (m["a"],), "hub")
    if m := ROUTE_RE.match(level):
        return Place(level, (m["a"], m["b"]), "nightwalk" if m["kind"] == "NightWalk" else "mission")
    return None


@dataclass
class ClueEvent:
    kind: str  # clue | accused | ending
    time: datetime | None
    flag: str  # the case flag ("Manifold"); for an ending, the person ("Larynde")
    number: int | None = None  # clue number
    place: Place | None = None  # where the player was
    detail: str = ""  # ending: Finale, EndingA, Accused


def _session_start(text: str) -> datetime | None:
    try:
        return datetime.strptime(text.strip(), "%a %b %d %H:%M:%S %Y").replace(tzinfo=UTC)
    except ValueError:
        return None


class ClueParser:
    """Feed EE.log lines in order; get clue events out. Remembers the level the player is in."""

    def __init__(self, flags: Iterable[str]) -> None:
        self.flags = tuple(flags)
        names = "|".join(re.escape(f) for f in self.flags) or "(?!)"
        self._flag_re = re.compile(rf"Dialogue: Boolean (?P<flag>{names})(?P<n>\d*)\s*$")
        self.started: datetime | None = None
        self.place: Place | None = None
        self.place_at: datetime | None = None
        self.in_tau = False  # False once the player loads anything outside the Tau system
        self._accuse_t: float | None = None

    def _when(self, t: float | None) -> datetime | None:
        return self.started + timedelta(seconds=t) if self.started and t is not None else None

    def feed(self, line: str) -> list[ClueEvent]:
        if "Dialogue: Boolean" not in line and "Level" not in line and "connected to" not in line:
            if self.started is None and "Current time:" in line and (m := START_RE.search(line)):
                self.started = _session_start(m["utc"])
            return []
        sm = STAMP_RE.match(line)
        t = float(sm["t"]) if sm else None
        if m := LEVEL_RE.search(line):
            self.in_tau = m["area"] == "TauFornax"
            self.place = place_of(m["level"]) if self.in_tau else None
            self.place_at = self._when(t)
            return []
        if "Dialogue: Boolean" not in line:
            return []
        if line.rstrip().endswith("Dialogue: Boolean Accuse"):
            self._accuse_t = t
            return []
        if m := self._flag_re.search(line):
            if m["n"]:
                return [ClueEvent("clue", self._when(t), m["flag"], int(m["n"]), self.place)]
            if self._accuse_t is not None and t is not None and 0 <= t - self._accuse_t <= ACCUSE_WINDOW:
                self._accuse_t = None
                return [ClueEvent("accused", self._when(t), m["flag"], place=self.place)]
            return []
        if m := ENDING_RE.search(line):
            return [ClueEvent("ending", self._when(t), m["who"], place=self.place, detail=m["what"])]
        return []


class ClueWatcher:
    """Reads EE.log from the top, then only what the game adds; starts over when it restarts."""

    def __init__(self, flags: Iterable[str], path: Path | None = None) -> None:
        self.flags = tuple(flags)
        self.path = path
        self.parser = ClueParser(self.flags)
        self._tailer: LogTailer | None = None
        self.lock = threading.Lock()

    def log_path(self) -> Path:
        return self.path or default_log_path()

    def poll(self) -> list[ClueEvent]:
        if self._tailer is None:
            self._tailer = LogTailer(self.log_path(), from_start=True)
        lines = self._tailer.poll()
        if self._tailer.reset:
            self.parser = ClueParser(self.flags)
        events: list[ClueEvent] = []
        for ln in lines:
            events += self.parser.feed(ln)
        return events


# -- the record per account ------------------------------------------------------------------


def _iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


def empty_ledger() -> dict:
    return {"found": {}, "by_hand": {}, "accused": {}, "endings": {}}


def load_ledger(path: Path) -> dict:
    """The saved record, each part the right type; a damaged file starts a fresh one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty_ledger()
    except (OSError, ValueError) as exc:
        log.warning("%s could not be read, starting a fresh clue record: %s", path.name, exc)
        return empty_ledger()
    out = empty_ledger()
    if isinstance(data, dict):
        for key in out:
            if isinstance(data.get(key), dict):
                out[key] = {k: v for k, v in data[key].items() if isinstance(v, dict | str)}
    return out


def save_ledger(path: Path, ledger: dict) -> None:
    atomic_write_text(path, json.dumps(ledger, indent=1))


def apply_events(ledger: dict, events: Iterable[ClueEvent], people: dict[str, str]) -> bool:
    """Merge log events into the record. ``people`` maps a person in an ending to a case flag.

    A clue keeps the time and place it was first seen, so reading the same log again
    changes nothing. Returns whether anything changed.
    """
    changed = False
    for e in events:
        if e.kind == "clue" and e.number is not None:
            got = ledger["found"].setdefault(e.flag, {})
            if str(e.number) not in got:
                got[str(e.number)] = {"at": _iso(e.time), "where": e.place.level if e.place else None}
                changed = True
        elif e.kind == "accused":
            if ledger["accused"].get(e.flag) != _iso(e.time):
                ledger["accused"][e.flag] = _iso(e.time)
                changed = True
        elif e.kind == "ending" and (flag := people.get(e.flag)):
            seen = ledger["endings"].setdefault(flag, {})
            key = f"{e.flag}{e.detail}"
            if key not in seen:
                seen[key] = _iso(e.time)
                changed = True
    return changed


def set_by_hand(ledger: dict, flag: str, number: int, found: bool | None) -> None:
    """Mark a clue found or missing by hand (for pickups the app never saw); None undoes it."""
    marks = ledger["by_hand"].setdefault(flag, {})
    if found is None:
        marks.pop(str(number), None)
    else:
        marks[str(number)] = bool(found)
