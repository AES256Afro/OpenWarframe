"""What drops at a place: a mission node, a planet, a bounty, an activity or an enemy."""

from __future__ import annotations

import re

from .names import mission_label
from .queries import Codex

MAX_PLACES = 4  # more matches than this are named, not listed with their drops
_EXTRA = re.compile(r"\s*\((?:Caches|Extra)\)$")


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.lower().replace("'", "")))


def _places(codex: Codex) -> list[dict]:
    """Every place in the drop tables: its name, the words it is known by, and how to read its rows."""
    out = []
    for r in codex.conn.execute(
        """SELECT nr.place, nr.planet, MAX(nr.game_mode) AS mode, MAX(nr.is_event) AS event,
                  MAX(n.mission_type) AS type, MAX(n.level_min) AS low, MAX(n.level_max) AS high
           FROM node_reward nr LEFT JOIN node n ON n.id = nr.node GROUP BY nr.place, nr.planet"""
    ):
        base = _EXTRA.sub("", r["place"])
        # caches and extra rewards are listed under the mission's name, with a mode of their own
        mode = r["mode"] if base != r["place"] else mission_label(r["type"] or r["mode"])
        level = f", level {r['low']}-{r['high']}" if r["high"] else ""
        event = ", only during an event" if r["event"] else ""
        out.append(
            {
                "name": f"{r['place']} ({r['planet']})",
                "about": f"{mode}{level}{event}",
                "exact": [_words(base), _words(f"{base} {r['planet']}")],
                "words": _words(f"{r['place']} {r['planet']} {mode} {r['mode']}"),
                "rows": (
                    "SELECT rotation, '' AS stage, item, item_name, chance FROM node_reward "
                    "WHERE place = ? AND planet = ?",
                    (r["place"], r["planet"]),
                ),
            }
        )
    for r in codex.conn.execute("SELECT DISTINCT bounty, region FROM bounty_reward"):
        out.append(
            {
                "name": f"{r['bounty']} ({r['region']})",
                "about": "bounty",
                "exact": [_words(r["bounty"])],
                "words": _words(f"{r['bounty']} {r['region']} bounties"),
                "rows": (
                    "SELECT rotation, stage, item, item_name, chance FROM bounty_reward "
                    "WHERE bounty = ? AND region = ?",
                    (r["bounty"], r["region"]),
                ),
            }
        )
    for r in codex.conn.execute("SELECT DISTINCT objective FROM transient_reward"):
        out.append(
            {
                "name": r["objective"],
                "about": "activity",
                "exact": [_words(r["objective"])],
                "words": _words(r["objective"]),
                "rows": (
                    "SELECT rotation, '' AS stage, item, item_name, chance FROM transient_reward "
                    "WHERE objective = ?",
                    (r["objective"],),
                ),
            }
        )
    for r in codex.conn.execute("SELECT DISTINCT enemy_name FROM enemy_drop"):
        out.append(
            {
                "name": r["enemy_name"],
                "about": "enemy; the chance is for this item once the enemy drops something of its kind",
                "exact": [_words(r["enemy_name"])],
                "words": _words(r["enemy_name"]),
                "rows": (
                    "SELECT '' AS rotation, kind AS stage, item, item_name, chance FROM enemy_drop "
                    "WHERE enemy_name = ?",
                    (r["enemy_name"],),
                ),
            }
        )
    return out


def what_drops_at(codex: Codex, place: str) -> dict:
    """The rewards of the places that ``place`` names, or only their names when it fits many.

    {"places": [{"name", "about", "groups": [{"title", "drops": [{"id", "name", "chance"}]}]}],
     "names": ["Hydron (Sedna): Defense", ...]}
    """
    asked = _words(place)
    if not asked:
        return {"places": [], "names": []}
    known = _places(codex)
    found = [p for p in known if asked in p["exact"]] or [p for p in known if asked <= p["words"]]
    if len(found) > MAX_PLACES:
        return {"places": [], "names": [f"{p['name']}: {p['about'].split(';')[0]}" for p in found]}
    places = []
    for p in found:
        groups: dict[str, dict[tuple, dict]] = {}
        for r in codex.conn.execute(*p["rows"]):
            title = " ".join(x for x in (r["rotation"] and f"Rotation {r['rotation']}", r["stage"]) if x)
            drop = {"id": r["item"], "name": r["item_name"], "chance": r["chance"]}
            groups.setdefault(title.strip(), {}).setdefault((r["item_name"], r["chance"]), drop)
        places.append(
            {
                "name": p["name"],
                "about": p["about"],
                "groups": [
                    {"title": t, "drops": sorted(g.values(), key=lambda d: -(d["chance"] or 0))}
                    for t, g in sorted(groups.items())
                ],
            }
        )
    return {"places": places, "names": []}
