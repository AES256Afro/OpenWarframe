"""The Fornax Informer mysteries: which clues you have, which are missing and where to look.

The cases, the guides' clue spots and the answers come from ``kb/tau/mysteries.yaml``.
Which clues you have comes from the clue record that ``live/clues.py`` keeps from the
game's log, plus any clue marked by hand.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from ..live.clues import Place


def load_mysteries(kb_root: Path | None) -> dict:
    if not kb_root:
        return {}
    path = kb_root / "tau" / "mysteries.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def people(kb: dict) -> dict[str, str]:
    """Person named in a case's ending flags -> that case's clue flag."""
    return {p: c["flag"] for c in kb.get("cases", []) for p in c.get("people", [])}


def place_label(place: Place | str | None, hubs: dict[str, str]) -> str | None:
    """'CasinoToDocksNightWalk' -> 'Nightwalk, Lastbloom Lounge to Manifold 90-BF'."""
    if isinstance(place, str):
        from ..live.clues import place_of

        place = place_of(place)
    if place is None:
        return None
    names = [hubs.get(e, e) for e in place.ends]
    if place.kind == "hub":
        return names[0]
    kind = place.level.split("To", 1)[1].removeprefix(place.ends[1]).rstrip("0123456789")
    kind = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", kind)
    what = "Nightwalk" if place.kind == "nightwalk" else f"{kind.strip()} mission"
    return f"{what}, {names[0]} to {names[1]}"


def _clue(ledger: dict, flag: str, n: int, hubs: dict[str, str]) -> dict:
    """Clue n of a case: found or not, and whether that came from the log or a mark by hand."""
    hand = (ledger.get("by_hand", {}).get(flag) or {}).get(str(n))
    seen = (ledger.get("found", {}).get(flag) or {}).get(str(n)) or {}
    return {
        "n": n,
        "found": hand if isinstance(hand, bool) else bool(seen),
        "marked": hand if isinstance(hand, bool) else None,  # the mark by hand, if any
        "at": seen.get("at"),  # when the log saw it picked up
        "where": place_label(seen.get("where"), hubs),
    }


def last_reset(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def build_mysteries(
    kb: dict,
    ledger: dict,
    *,
    here: Place | None = None,
    here_at: datetime | None = None,
    log: dict | None = None,
    now: datetime | None = None,
) -> dict:
    if not kb.get("cases"):
        return {"available": False}
    now = now or datetime.now(UTC)
    hubs = {c["level"]: c["hub"] for c in kb["cases"]}
    reset = last_reset(now)
    cases = []
    for c in kb["cases"]:
        flag, total, inside = c["flag"], int(c["clues"]), int(c["inside"])
        clues = [
            {**_clue(ledger, flag, n, hubs), "area": "inside" if n <= inside else "outside"}
            for n in range(1, total + 1)
        ]
        accused = ledger.get("accused", {}).get(flag)
        endings = ledger.get("endings", {}).get(flag) or {}
        here_area = None
        if here and c["level"] in here.ends:
            here_area = "inside" if here.kind == "hub" else "outside"
        cases.append(
            {
                "id": c["id"],
                "flag": flag,
                "title": c["title"],
                "hub": c["hub"],
                "newsstand": c.get("newsstand"),
                "pictures": c.get("pictures"),
                "inside": inside,
                "clues": clues,
                "have": sum(x["found"] for x in clues),
                "spots": c.get("spots", []),
                "answer": c.get("answer"),
                "accused_at": accused,
                # a wrong accusation locks the case until the next reset
                "accused_today": bool(accused and datetime.fromisoformat(accused) >= reset),
                # the game sets a case's ending flags at the talk with the culprit, before
                # the last talk with the person who asked; so this is "solved", not "closed"
                "solved_at": min(endings.values()) if endings else None,
                "here": here_area,
            }
        )
    log = log or {}
    return {
        "available": True,
        "how_it_works": kb.get("how_it_works", []),
        "sources": kb.get("sources", []),
        "last_verified": str(kb.get("last_verified") or ""),
        "cases": cases,
        "next_reset": (reset + timedelta(days=1)).isoformat(),
        "here": (
            {
                "label": place_label(here, hubs),
                "kind": here.kind,
                "since": here_at.isoformat() if here_at else None,
                "live": bool(log.get("live")),
            }
            if here
            else None
        ),
        "log": log,
    }
