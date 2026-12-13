"""Tau (Update 45) loot planner.

Every new Tau item, what you already have, where each piece drops (DE's drop tables via
the codex, plus the vendor and rank facts in ``kb/tau/tau.yaml``), the Fornax Alliance and
Cleaving Glaive ranks, and which Tau activity drops the most of what you still need.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import yaml

from ..codex import Codex
from ..codex.names import mission_label
from ..inventory import Inventory
from ..report.model import Report

TAU_PLANETS = ("Fornax", "Perita")
BOUNTY_REGION = "Fornax"
# enemy families that only fight in the Tau system (drop tables name them this way);
# the Hokra Brothers come in Tau Steel Path missions
TAU_ENEMY_PREFIXES = ("Drowner ", "Sump ", "Alliance ", "Hokra-")
TAU_QUEST = "/Lotus/Types/Keys/TauFornaxQuest/TauFornaxQuestKeyChain"
STANDING_CAP_BASE, STANDING_CAP_PER_MR = 16000, 500
_BOUNTY = re.compile(r"Level (\d+) - (\d+) Tau Fornax (\w+) Bounty")


def load_tau_kb(kb_root: Path | None) -> dict:
    if not kb_root:
        return {}
    path = kb_root / "tau" / "tau.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def daily_standing_cap(mastery_rank: int) -> int:
    """Standing a syndicate can give per day: 16,000 + 500 per Mastery Rank."""
    return STANDING_CAP_BASE + STANDING_CAP_PER_MR * max(0, mastery_rank)


def _ids(item) -> list[str]:
    """A kb item is one uniqueName or a list of them (two items share a name in game data)."""
    return [item] if isinstance(item, str) else [x for x in item or [] if isinstance(x, str)]


def _held(item, inventory: Inventory | None) -> int | None:
    return None if inventory is None else sum(inventory.count(u) for u in _ids(item))


def _have(uid: str, category: str, inventory: Inventory | None) -> int | None:
    """Copies held, or None when there is no inventory to tell."""
    if inventory is None:
        return None
    if category in ("Mod", "Arcane"):
        m = inventory.mods.get(uid)
        return (m["unranked"] + len(m["ranks"])) if m else 0
    return inventory.count(uid)


def _dedupe_sources(sources) -> list[dict]:
    """Codex sources as rows, without the duplicate rows WFCD's data sometimes repeats."""
    seen: set[tuple] = set()
    out: list[dict] = []
    for s in sources:
        if s.kind == "market":
            continue
        key = (s.kind, s.where, s.detail)
        if key in seen:
            continue
        seen.add(key)
        where, detail = s.where, s.detail
        if s.kind == "bounty" and "Tau Fornax" in where:
            # Fornax bounties have no reward rotations; the table files them under C
            where, detail = where.removesuffix(" (Fornax)"), detail.removeprefix("rotation C - ")
        out.append({"kind": s.kind, "where": where, "detail": detail, "chance": s.chance})
    out.sort(key=lambda r: (r["chance"] is None, -(r["chance"] or 0)))
    return out


def _vendor_rows(kb: dict, uid: str, codex: Codex | None = None) -> list[dict]:
    """Vendor offers from the kb for an item, a part, or the blueprint of either."""
    ids = {uid, *(codex.graph.blueprints_for(uid) if codex else [])}
    return [
        {
            "kind": "vendor",
            "where": v.get("vendor", "Vendor"),
            "detail": ", ".join(str(x) for x in (v.get("cost"), v.get("rank_label")) if x) or "price unknown",
            "chance": None,
        }
        for v in kb.get("vendors", [])
        if v.get("item") in ids
    ]


def _parts(codex: Codex, uid: str) -> list[tuple[str, int]]:
    """(ingredient, count) of an item's own recipe that are its parts and blueprint.

    The main blueprint comes first; resources (Chips, Orokin Cells...) are left out.
    """
    out: list[tuple[str, int]] = []
    recipes = codex.recipes_for(uid)
    if not recipes:
        return out
    recipe = recipes[0]["unique_name"]
    out.append((recipe, 1))
    for ing in codex.ingredients(recipe):
        if codex.is_component(ing["item"]):
            out.append((ing["item"], int(ing["count"] or 1)))
    return out


def build_items(report: Report, codex: Codex, inventory: Inventory | None, kb: dict) -> list[dict]:
    """One row per Tau item in the kb groups; warframes and weapons carry their parts."""
    owned = {o.unique_name: o for o in report.owned}
    market = dict(codex.conn.execute("SELECT unique_name, slug FROM market_item"))
    rows: list[dict] = []
    for group in kb.get("groups", []):
        for uid in group.get("items", []):
            item = codex.item(uid)
            if not item:
                continue
            category = item.get("category") or ""
            o = owned.get(uid)
            have = _have(uid, category, inventory)
            if o is not None and o.mastered:
                status = "Mastered"
            elif o is not None or (inventory is not None and inventory.owns(uid)) or have:
                status = "Owned"
            elif have is None and category in ("Mod", "Arcane"):
                status = "Unknown"  # mods and arcanes need the inventory
            else:
                status = "Missing"
            done = status in ("Mastered", "Owned")
            parts = []
            for part, need in _parts(codex, uid) if category not in ("Mod", "Arcane") else []:
                held = inventory.count(part) if inventory else None
                # a built part also counts as its blueprint, and the other way round
                for bp in codex.graph.blueprints_for(part) if inventory else []:
                    held = (held or 0) + inventory.count(bp)
                parts.append(
                    {
                        "id": part,
                        "name": codex.display_name(part),
                        "need": need,
                        "have": held,
                        "short": None if done else (None if held is None else max(0, need - held)),
                        "sources": (_dedupe_sources(codex.sources_for(part)) + _vendor_rows(kb, part, codex))[
                            :8
                        ],
                    }
                )
            sources = _dedupe_sources(codex.sources_for(uid)) + _vendor_rows(kb, uid, codex)
            rows.append(
                {
                    "id": uid,
                    "name": item.get("name") or codex.name_of(uid),
                    "group": group.get("id"),
                    "group_title": group.get("title"),
                    "category": category,
                    "status": status,
                    "count": have,
                    "need": not done and status != "Unknown",
                    "sources": sources[:8],
                    "best": _best(sources),
                    "parts": parts,
                    "slug": market.get(uid),
                    "price": None,
                }
            )
    return rows


def _best(sources: list[dict]) -> str | None:
    if not sources:
        return None
    s = sources[0]
    return f"{s['where']}: {s['detail']}"


def _fill(spares: list[dict], limit: int) -> tuple[int, list[dict]]:
    """Turn-ins from ``spares`` worth as much of ``limit`` as possible without going over it.

    Standing past a rank's cap or the daily limit is lost, so this is a small bounded
    knapsack over the spare counts; ``limit`` is at most one rank's width, which keeps it small.
    """
    order = sorted(spares, key=lambda x: x["value"])
    reach: dict[int, tuple] = {0: ()}
    for i, sp in enumerate(order):
        for total, used in list(reach.items()):
            for k in range(1, sp["count"] + 1):
                t = total + k * sp["value"]
                if t > limit:
                    break
                reach.setdefault(t, (*used, (i, k)))
    best = max(reach)
    return best, [
        {"name": order[i]["name"], "count": k, "standing": k * order[i]["value"]} for i, k in reach[best]
    ]


def later_needs(syn: dict, rank: int, inventory: Inventory | None) -> list[dict]:
    """Sacrifice items the rank-ups after the next one ask for and you don't hold.

    What you hold goes to the next rank-up first; the rest counts toward later ranks.
    Cards and specimens show up here once turned in, which is easy to do by mistake.
    """
    if inventory is None:
        return []
    nxt_need: dict[tuple, int] = defaultdict(int)
    later: dict[tuple, dict] = {}
    for r in syn.get("ranks", []):
        for s in r.get("sacrifice", []):
            key = tuple(_ids(s["item"]))
            if r["rank"] == rank + 1:
                nxt_need[key] += int(s["count"])
            elif r["rank"] > rank + 1:
                row = later.setdefault(key, {"need": 0, "ranks": []})
                row["need"] += int(s["count"])
                row["ranks"].append(r["rank"])
    out = []
    for key, row in later.items():
        have = max(0, (_held(list(key), inventory) or 0) - nxt_need.get(key, 0))
        if row["need"] > have:
            out.append(
                {
                    "ids": list(key),
                    "need": row["need"],
                    "have": have,
                    "short": row["need"] - have,
                    "ranks": row["ranks"],
                }
            )
    return out


def turn_in_plan(
    syn: dict,
    rank: int,
    standing: int,
    floor: int,
    inventory: Inventory,
    codex: Codex,
    daily_left: int | None,
    ranks: dict[int, dict],
) -> dict:
    """What to turn in now, and whether a rank-up fits in between.

    Cards and specimens are both turn-in items and the sacrifice for later rank-ups, so
    the plan keeps what every rank above this one asks for. Turn-ins stop at the standing
    the current rank can still hold and at today's limit; when that fills the rank and the
    sacrifice and credits are there, it ranks up and fills the next rank the same way.
    """
    future = [
        (set(_ids(s["item"])), int(s["count"]), r["rank"])
        for r in syn.get("ranks", [])
        if r["rank"] > rank
        for s in r.get("sacrifice", [])
    ]
    spares, keep = [], []
    for t in syn.get("standing_items", []):
        ids = set(_ids(t["item"]))
        held = _held(list(ids), inventory) or 0
        wanted = [(c, rk) for need_ids, c, rk in future if need_ids & ids]
        need = sum(c for c, _ in wanted)
        name = codex.name_of(_ids(t["item"])[0])
        if held and need:
            keep.append({"name": name, "held": held, "need": need, "ranks": sorted({rk for _, rk in wanted})})
        if held > need:
            spares.append({"name": name, "value": int(t["standing"]), "count": held - need})

    def width(r: int) -> int:
        nxt, cur = ranks.get(r + 1), ranks.get(r, {})
        return int(nxt.get("standing") or 0) if nxt else int(cur.get("max") or 0)

    budget = daily_left if daily_left is not None else 10**9
    room = max(0, floor + width(rank) - standing)
    steps: list[dict] = []
    total, items = _fill(spares, min(room, budget))
    if items:
        steps.append({"kind": "turn_in", "items": items, "standing": total})
    nxt = ranks.get(rank + 1)
    can_rank_up = bool(nxt) and (
        all((_held(_ids(s["item"]), inventory) or 0) >= int(s["count"]) for s in nxt.get("sacrifice", []))
        and (inventory.credits or 0) >= int(nxt.get("credits") or 0)
    )
    # the most turn-ins could add today: up to the rank cap, or on into the next rank
    fits = min(budget, room + (width(rank + 1) if can_rank_up else 0))
    if nxt and total == room and can_rank_up:
        steps.append({"kind": "rank_up", "rank": nxt["rank"], "title": nxt.get("title")})
        used = {x["name"]: x["count"] for x in items}
        left = [{**sp, "count": sp["count"] - used.get(sp["name"], 0)} for sp in spares]
        more, items2 = _fill([sp for sp in left if sp["count"]], min(width(rank + 1), budget - total))
        if items2:
            steps.append({"kind": "turn_in", "items": items2, "standing": more})
    spare_total = sum(sp["value"] * sp["count"] for sp in spares)
    return {"steps": steps, "keep": keep, "spare_total": spare_total, "room": room, "fits": fits}


def tomorrow_cover(
    syn: dict,
    rank: int,
    standing: int,
    floor: int,
    inventory: Inventory,
    codex: Codex,
    cap: int,
    ranks: dict[int, dict],
) -> dict:
    """How much of the next day's limit the spare turn-in items already cover, by the same
    plan run with a fresh daily limit: so farming can stop once that is enough."""
    plan = turn_in_plan(syn, rank, standing, floor, inventory, codex, cap, ranks)
    cover = sum(st["standing"] for st in plan["steps"] if st["kind"] == "turn_in")
    up = next((st["rank"] for st in plan["steps"] if st["kind"] == "rank_up"), None)
    return {"cover": cover, "fits": plan["fits"], "rank_up": up}


def build_syndicates(
    report: Report,
    inventory: Inventory | None,
    codex: Codex,
    kb: dict,
    daily_left: dict[str, int] | None = None,
) -> list[dict]:
    """Rank, standing and what the next rank-up still needs, for each Tau syndicate.

    ``daily_left`` is the profile's standing still to earn today per syndicate key
    (DailyAffiliation<Key>); both Tau syndicates have their own allowance there.
    """
    have_rows = {s.tag: s for s in report.syndicates}
    cap = daily_standing_cap(report.mastery.rank)
    out: list[dict] = []
    for syn in kb.get("syndicates", []):
        row = have_rows.get(syn["tag"])
        rank = row.rank if row else 0
        standing = row.standing if row else 0
        ranks = {r["rank"]: r for r in syn.get("ranks", [])}
        cur, nxt = ranks.get(rank, {}), ranks.get(rank + 1)
        # The profile keeps standing as a running total (rank 2 starts at 27,000); the
        # wiki lists what each rank asks for on its own. Rank r starts at the sum of the
        # amounts for ranks 1..r.
        floor = sum(int(ranks[k].get("standing") or 0) for k in range(1, rank + 1) if k in ranks)
        width = int(nxt.get("standing") or 0) if nxt else int(cur.get("max") or 0)
        next_info = None

        def sources(ids: list[str]) -> dict:
            return {
                "where": _best(_dedupe_sources(codex.sources_for(ids[0]))),
                # a sure source next to the drop chance (Garvon sells each card)
                "buy": [f"{v['where']}: {v['detail']}" for uid in ids for v in _vendor_rows(kb, uid, codex)],
            }

        later = [
            {"id": x["ids"][0], "name": codex.name_of(x["ids"][0]), **x, **sources(x["ids"])}
            for x in later_needs(syn, rank, inventory)
        ]
        for x in later:
            del x["ids"]
        if nxt:
            sacrifice = []
            for s in nxt.get("sacrifice", []):
                ids = _ids(s["item"])
                held = _held(ids, inventory)
                sacrifice.append(
                    {
                        "id": ids[0],
                        "name": codex.name_of(ids[0]),
                        "need": s["count"],
                        "have": held,
                        "short": None if held is None else max(0, s["count"] - held),
                        **sources(ids),
                    }
                )
            short = max(0, floor + width - standing)
            next_info = {
                "rank": nxt["rank"],
                "title": nxt.get("title"),
                "standing": width,
                "standing_short": short,
                "days": -(-short // cap) if short else 0,
                "credits": nxt.get("credits"),
                "sacrifice": sacrifice,
                "unlocks": nxt.get("unlocks"),
                "ready": short == 0
                and all(x["short"] == 0 for x in sacrifice)
                and (inventory is None or (inventory.credits or 0) >= int(nxt.get("credits") or 0)),
            }
        in_hand = []
        for t in syn.get("standing_items", []):
            ids = _ids(t["item"])
            n = _held(ids, inventory)
            if n:
                in_hand.append(
                    {"name": codex.name_of(ids[0]), "count": n, "standing": n * int(t["standing"])}
                )
        left = (daily_left or {}).get(syn.get("daily_key", ""))
        tonight = dict(syn.get("tonight") or {})
        shop = tonight.pop("shop", None)
        if shop and inventory is not None:
            # spare = held beyond what every rank above this one asks for
            cur_ids = set(_ids(shop["currency"]))
            kept = sum(
                int(s["count"])
                for r in syn.get("ranks", [])
                if r["rank"] > rank
                for s in r.get("sacrifice", [])
                if cur_ids & set(_ids(s["item"]))
            )
            held_cur = _held(shop["currency"], inventory) or 0
            shop = {
                **shop,
                "currency": codex.name_of(_ids(shop["currency"])[0]),
                "held": held_cur,
                "spare": max(0, held_cur - kept),
            }
        else:
            shop = None
        plan = (
            turn_in_plan(syn, rank, standing, floor, inventory, codex, left, ranks)
            if inventory is not None
            else None
        )
        tomorrow = (
            tomorrow_cover(syn, rank, standing, floor, inventory, codex, cap, ranks)
            if inventory is not None
            else None
        )
        out.append(
            {
                "tag": syn["tag"],
                "name": syn["name"],
                "daily_left": left,
                "in_hand": in_hand,
                "in_hand_total": sum(x["standing"] for x in in_hand),
                "plan": plan,
                "tomorrow": tomorrow,
                "later": later,
                "tonight": tonight,
                "shop": shop,
                "standing_items": [
                    {"name": codex.name_of(_ids(t["item"])[0]), "standing": t["standing"]}
                    for t in syn.get("standing_items", [])
                ],
                "where": syn.get("where"),
                "earn": syn.get("earn"),
                "rank": rank,
                "title": cur.get("title"),
                "standing": standing,
                # standing earned inside the current rank, out of what the rank holds
                "in_rank": max(0, standing - floor),
                "rank_width": width,
                "joined": row is not None,
                "daily_cap": cap,
                "next": next_info,
            }
        )
    return out


def _pool_rows(codex: Codex, tau_ids: set[str]) -> list[dict]:
    """Every Tau reward pool: nodes and transit missions, Fornax bounties, and the enemies
    that drop a Tau item (a Tau-only family, or any enemy with a Tau item in its table)."""
    conn = codex.conn
    nodes = {
        r[0]: r[1:] for r in conn.execute("SELECT id, mission_type, faction, level_min, level_max FROM node")
    }
    pools: dict[tuple, dict] = {}

    def pool(key: tuple, **info) -> dict:
        if key not in pools:
            pools[key] = {**info, "rotations": defaultdict(dict)}
        return pools[key]

    def put(p: dict, rot: str, name: str, item: str | None, chance: float) -> None:
        # WFCD's data repeats some rows; keep one, at the higher chance
        old = p["rotations"][rot].get(name, (None, 0.0))[1]
        p["rotations"][rot][name] = (item, max(chance, old))

    q = ",".join("?" * len(TAU_PLANETS))
    for planet, place, node, mode, rot, name, item, chance in conn.execute(
        f"""SELECT planet, place, node, game_mode, rotation, item_name, item, chance FROM node_reward
            WHERE planet IN ({q}) AND NOT is_event""",
        TAU_PLANETS,
    ):
        info = nodes.get(node) or (None, None, None, None)
        p = pool(
            ("node", planet, place),
            kind="Mission",
            place=f"{place} ({planet})",
            mission=mission_label(info[0] or mode),
            faction=info[1],
            level=f"{info[2]}-{info[3]}" if info[2] is not None else "",
        )
        put(p, rot, name, item, chance or 0)
    for bounty, rot, stage, name, item, chance in conn.execute(
        "SELECT bounty, rotation, stage, item_name, item, chance FROM bounty_reward WHERE region = ?",
        (BOUNTY_REGION,),
    ):
        p = pool(("bounty", bounty), kind="Bounty", place=bounty, mission="Bounty", faction=None, level="")
        put(p, stage or rot, name, item, chance or 0)
    rows = list(
        conn.execute("SELECT enemy_name, item_name, item, kind, chance, enemy_drop_chance FROM enemy_drop")
    )
    enemies = {r[0] for r in rows if r[2] in tau_ids or r[0].startswith(TAU_ENEMY_PREFIXES)}
    for enemy, name, item, _kind, chance, drop in rows:
        if enemy not in enemies:
            continue
        # per kill: the chance the enemy drops this kind at all, times this item's share
        per_kill = (chance or 0) * (drop if drop is not None else 100) / 100
        p = pool(("enemy", enemy), kind="Enemy", place=enemy, mission="", faction=None, level="")
        put(p, "per kill", name, item, round(per_kill, 4))
    return list(pools.values())


def _rank(pools: list[dict], need: set[str], ignore: set[str]) -> list[dict]:
    """Pools scored by the best rotation's summed chance of needed drops.

    Drops in ``ignore`` (Chips: every Fornax reward table has them) still show, but do not
    move a pool up the list.
    """
    out: list[dict] = []
    for p in pools:
        rotations = []
        best_score, best_rot = 0.0, None
        for rot in sorted(p["rotations"]):
            entries = sorted(p["rotations"][rot].items(), key=lambda kv: -kv[1][1])
            score = sum(c for _n, (it, c) in entries if it in need and it not in ignore)
            if score > best_score:
                best_score, best_rot = score, rot
            rotations.append(
                {
                    "rotation": rot,
                    "drops": [
                        {"name": n, "chance": round(c, 4), "need": it in need and it not in ignore}
                        for n, (it, c) in entries
                    ],
                }
            )
        needs = sorted({d["name"] for r in rotations for d in r["drops"] if d["need"]})
        out.append(
            {
                "id": f"{p['kind']}:{p['place']}",
                "kind": p["kind"],
                "place": p["place"],
                "mission": p["mission"],
                "faction": p["faction"],
                "level": p["level"],
                "score": round(best_score, 3),
                "best_rotation": best_rot,
                "needs": needs,
                "rotations": rotations,
            }
        )
    out.sort(key=lambda a: (-a["score"], a["kind"], a["place"]))
    return out


def build_activities(
    codex: Codex, need: set[str], tau_ids: set[str], ignore: set[str], enemy_notes: dict | None = None
) -> dict:
    """Missions and bounties (per run) and enemies (per kill), each ranked by what you need.

    ``need`` holds uniqueNames still wanted; ``tau_ids`` every Tau item, part and
    resource, which decides which enemies belong on the list.
    """
    pools = _pool_rows(codex, tau_ids)
    runs = _rank([p for p in pools if p["kind"] != "Enemy"], need, ignore)
    kills = _rank([p for p in pools if p["kind"] == "Enemy"], need, ignore)
    # an enemy that drops nothing Tau-related is noise here
    for k in kills:
        k["mission"] = next((n for pre, n in (enemy_notes or {}).items() if k["place"].startswith(pre)), "")
    return {"runs": runs, "enemies": kills}


def _need_ids(items: list[dict], syndicates: list[dict]) -> set[str]:
    need: set[str] = set()
    for it in items:
        if not it["need"]:
            continue
        if it["parts"]:
            need.update(p["id"] for p in it["parts"] if p["short"] is None or p["short"] > 0)
            # a part drops as its blueprint
        else:
            need.add(it["id"])
    for s in syndicates:
        for x in (s["next"] or {}).get("sacrifice", []):
            if x["short"] is None or x["short"] > 0:
                need.add(x["id"])
    return need


def _tau_ids(items: list[dict], kb: dict) -> set[str]:
    out = {it["id"] for it in items} | {p["id"] for it in items for p in it["parts"]}
    for syn in kb.get("syndicates", []):
        for r in syn.get("ranks", []):
            for x in r.get("sacrifice", []):
                out.update(_ids(x["item"]))
        for x in syn.get("standing_items", []):
            out.update(_ids(x["item"]))
    return out


def quest_done(report: Report, inventory: Inventory | None) -> bool | None:
    """Whether the Tau quest is finished. The inventory says so directly; a profile with
    Fornax Alliance standing or a cleared Tau node also proves it (both need the quest)."""
    if inventory is not None and inventory.quests and inventory.quests.get(TAU_QUEST):
        return True
    if any(s.tag == "TauFornaxSyndicate" for s in report.syndicates):
        return True
    if any(n.node.startswith("TauNode") and n.completed for n in report.nodes):
        return True
    if inventory is not None and inventory.quests is not None:
        return False
    return None


def _inventory_before_tau(inventory: Inventory | None, report: Report) -> bool:
    """The inventory file predates Tau: it can't show Tau items, so counts read as zero."""
    if inventory is None or inventory.quests is None:
        return False
    return not inventory.quests.get(TAU_QUEST) and bool(quest_done(report, None))


def _hub_names(data, hubs: dict[str, str]):
    """Rewrite DE's bounty names ("Level 55 - 60 Tau Fornax Casino Bounty") as the hub the
    player sees ("Lastbloom Lounge bounty, level 55-60"), everywhere in the result."""
    if isinstance(data, str):
        return _BOUNTY.sub(lambda m: f"{hubs.get(m[3], m[3])} bounty, level {m[1]}-{m[2]}", data)
    if isinstance(data, list):
        return [_hub_names(x, hubs) for x in data]
    if isinstance(data, dict):
        return {k: _hub_names(v, hubs) for k, v in data.items()}
    return data


def build_tau(
    report: Report,
    codex: Codex,
    inventory: Inventory | None,
    kb_root: Path | None = None,
    daily_left: dict[str, int] | None = None,
) -> dict:
    kb = load_tau_kb(kb_root)
    if not kb:
        return {"available": False}
    items = build_items(report, codex, inventory, kb)
    syndicates = build_syndicates(report, inventory, codex, kb, daily_left)
    need = _need_ids(items, syndicates)
    tau_ids = _tau_ids(items, kb)
    # parts drop as blueprints: add each part's blueprint so the pools match it
    for ids in (need, tau_ids):
        for uid in list(ids):
            ids.update(codex.graph.blueprints_for(uid))
    ignore = {u for x in kb.get("score_ignore", []) for u in _ids(x)}
    activities = build_activities(codex, need, tau_ids, ignore, kb.get("enemy_notes"))
    for run in activities["runs"]:
        alias = (kb.get("mission_aliases") or {}).get(run["place"])
        if alias:
            run["mission"] = alias
    hubs = kb.get("bounty_hubs") or {}
    items, syndicates, runs = (
        _hub_names(items, hubs),
        _hub_names(syndicates, hubs),
        _hub_names(activities["runs"], hubs),
    )
    return {
        "available": True,
        "quest_done": quest_done(report, inventory),
        "inventory_before_tau": _inventory_before_tau(inventory, report),
        "syndicates": syndicates,
        "items": items,
        "runs": runs,
        "enemies": activities["enemies"],
        "groups": [{"id": g["id"], "title": g["title"], "note": g.get("note")} for g in kb.get("groups", [])],
        "advice": kb.get("advice", []),
        "last_verified": str(kb.get("last_verified") or ""),
        "sources": kb.get("sources", []),
    }
