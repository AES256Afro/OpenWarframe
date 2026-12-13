"""What to play on Tau tonight, per goal: the "Tonight on Tau" box on the Tau page.

Built from the planner's output (``guide.tau.build_tau``) and the report, so every step
points at numbers the page already shows. Each syndicate's ``tonight`` block in
``kb/tau/tau.yaml`` says where turn-ins go and what pays standing directly.

Standing is capped per day and standing past the cap is lost, but turn-in items (cards,
specimens) keep until they are turned in. So once a syndicate's limit is reached, its
goal switches from earning standing to farming turn-in items for the next day.
"""

from __future__ import annotations

import math
import re

from ..report.model import Report
from .mastery import tau_units

QTY = re.compile(r"^(\d+)X\s+")
LEVEL = re.compile(r"level (\d+)-(\d+)")
NO_MASTERY = ("Mod", "Arcane")


def _split(name: str) -> tuple[int, str]:
    """'4X Fornax Alliance Queen Card' -> (4, 'Fornax Alliance Queen Card')."""
    m = QTY.match(name)
    return (int(m.group(1)), name[m.end() :]) if m else (1, name)


def _num(n: float) -> str:
    return f"{round(n):,}"


def _pct(n: float) -> str:
    return f"{n:.1f}".rstrip("0").rstrip(".") + "%"


def _step(
    do: str, detail: str | None = None, items: list[str] | None = None, flag: str | None = None
) -> dict:
    return {"do": do, "detail": detail, "items": items or [], "flag": flag}


def _tier(pool: dict) -> str | None:
    m = LEVEL.search(pool.get("place") or "")
    return f"{m.group(1)}-{m.group(2)}" if m and pool.get("kind") == "Bounty" else None


def _label(pool: dict) -> str:
    """Where to go, in words. Fornax hubs share one bounty table per level, so a bounty
    reads as its level at any hub."""
    tier = _tier(pool)
    if tier:
        return f"Level {tier} Fornax bounty (any hub)"
    if pool.get("kind") == "Enemy":
        return f"{pool['place']} ({pool['mission']})" if pool.get("mission") else pool["place"]
    mission = pool.get("mission")
    return f"{pool['place']} {mission}" if mission and mission not in pool["place"] else pool["place"]


def _per(pool: dict, rotation: str | None) -> str:
    if pool.get("kind") == "Enemy":
        return "a kill"
    if _tier(pool):
        return "a bounty"
    return "a rotation" if rotation and len(rotation) == 1 else "a run"


def turn_in_sources(tau: dict, syn: dict) -> list[dict]:
    """Missions, bounties and kills ranked by what their drops are worth once turned in
    to ``syn``: chance x count x standing per item, over the best rotation."""
    values = {x["name"]: int(x["standing"]) for x in syn.get("standing_items", [])}
    out: list[dict] = []
    seen: set[tuple] = set()
    for pool in [*tau.get("runs", []), *tau.get("enemies", [])]:
        best, best_rot, top = 0.0, None, []
        for rot in pool.get("rotations", []):
            total, hits = 0.0, []
            for d in rot.get("drops", []):
                qty, name = _split(d["name"])
                if name in values:
                    total += (d["chance"] or 0) / 100 * qty * values[name]
                    hits.append(d)
            if total > best:
                best, best_rot, top = total, rot["rotation"], hits
        if not best:
            continue
        key = (_label(pool), round(best))
        if key in seen:
            continue
        seen.add(key)
        out.append({"pool": pool, "label": key[0], "rotation": best_rot, "standing": best, "top": top})
    out.sort(key=lambda r: -r["standing"])
    return out


def _rank_needs(syn: dict) -> dict[str, list[int]]:
    """Items a rank-up is still short of, with the ranks that ask for them."""
    out: dict[str, list[int]] = {}
    nxt = syn.get("next") or {}
    for x in nxt.get("sacrifice", []):
        if x.get("short"):
            out.setdefault(x["name"], []).append(nxt["rank"])
    for x in syn.get("later") or []:
        out.setdefault(x["name"], []).extend(x["ranks"])
    return out


def _wanted(src: dict, needs: dict[str, list[int]]) -> list[str]:
    names = [_split(d["name"])[1] for d in src["top"]]
    return [n for n in dict.fromkeys(names) if n in needs]


def _source_line(src: dict, needs: dict[str, list[int]] | None = None) -> str:
    shown = src["top"][:4]
    what = ", ".join(f"{d['name']} {_pct(d['chance'])}" for d in shown)
    rot = src["rotation"] if src["rotation"] and len(src["rotation"]) == 1 else None
    where = src["label"] + (f", rotation {rot}" if rot else "")
    line = f"{where}: about {_num(src['standing'])} standing {_per(src['pool'], rot)} ({what})"
    wanted = _wanted(src, needs or {})
    if wanted:
        ranks = _ranks(sorted({r for n in wanted for r in needs[n]}))
        if len(wanted) == len({_split(d["name"])[1] for d in shown}):
            line += f". Needed for {ranks}"
        else:
            line += f". {_and(wanted)}: needed for {ranks}"
    return line


def _plan_lines(plan: dict) -> tuple[int, list[str]]:
    lines, total = [], 0
    for st in plan.get("steps", []):
        if st["kind"] == "rank_up":
            lines.append(f"Rank up to {st['title']}")
        else:
            total += st["standing"]
            lines.append(
                "Turn in "
                + ", ".join(f"{x['count']} {x['name']}" for x in st["items"])
                + f" ({_num(st['standing'])})"
            )
    return total, lines


def _after(syn: dict) -> int | None:
    """Standing still to earn today once the planned turn-ins are in; None when unknown."""
    left = syn.get("daily_left")
    if left is None:
        return None
    total, _ = _plan_lines(syn.get("plan") or {})
    return max(0, left - total)


def _turn_in_step(syn: dict) -> dict | None:
    plan = syn.get("plan") or {}
    if not plan.get("steps"):
        return None
    total, lines = _plan_lines(plan)
    where = (syn.get("tonight") or {}).get("turn_in_at") or syn["name"]
    detail = "In this order. Only what fits under the rank's cap and today's limit"
    detail += (
        "; cards and specimens later rank-ups ask for stay in your inventory." if plan.get("keep") else "."
    )
    keep = [f"{_num(min(k['held'], k['need']))} {k['name']}" for k in plan.get("keep", []) if k.get("held")]
    if keep:
        lines.append("Keep " + ", ".join(keep) + ": later rank-ups ask for them")
    return _step(f"Turn in at {where}", detail, lines, "quick")


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _ranks(ranks: list[int]) -> str:
    return f"rank {ranks[0]}" if len(ranks) == 1 else "ranks " + _and([str(r) for r in ranks])


def _later_step(syn: dict) -> dict | None:
    """What the rank-ups after the next one still need, so it gets collected (and kept)."""
    later = syn.get("later") or []
    if not later:
        return None
    lines = []
    for x in later:
        line = f"{x['name']}: {_num(x['short'])} more for {_ranks(x['ranks'])}"
        if x.get("where"):
            line += f". {x['where']}"
        if x.get("buy"):
            line += f"; or buy from {x['buy'][0]}"
        lines.append(line)
    detail = "No rush: collect them as you go."
    held_back = _turn_in_names(syn, later)
    if held_back:
        detail += f" Hold on to any {_and(held_back)} you pick up: they also count as turn-in items."
    return _step("Later rank-ups still need", detail, lines)


def _turn_in_names(syn: dict, rows: list[dict]) -> list[str]:
    turn_in = {x["name"] for x in syn.get("standing_items", [])}
    return [x["name"] for x in rows if x["name"] in turn_in]


def _hold_step(syn: dict) -> dict | None:
    """For the mix: a reminder not to turn in what a later rank-up asks for."""
    turn_in = {x["name"] for x in syn.get("standing_items", [])}
    rows = [x for x in syn.get("later") or [] if x["name"] in turn_in]
    if not rows:
        return None
    return _step(
        f"Keep the {syn['name']} items later rank-ups need",
        "They count as turn-in items too, so they are easy to hand in by mistake.",
        [f"{x['name']}: {_num(x['short'])} more for {_ranks(x['ranks'])}" for x in rows],
    )


def _shortfall_steps(syn: dict) -> list[dict]:
    nxt = syn.get("next") or {}
    out = []
    for x in nxt.get("sacrifice", []):
        if not x.get("short"):
            continue
        items = [x["where"]] if x.get("where") else []
        items += [f"Or buy from {b}" for b in x.get("buy", [])]
        out.append(
            _step(
                f"Get {x['name']}: {_num(x['short'])} more for rank {nxt['rank']}",
                f"Rank {nxt['rank']} {nxt.get('title') or ''} asks for {_num(x['need'])}; you have {_num(x['have'] or 0)}.",
                items,
            )
        )
    return out


def _bounty_tiers(tau: dict) -> dict[str, dict]:
    """One bounty per level (hubs share a table), with its final-stage drops."""
    out: dict[str, dict] = {}
    for pool in tau.get("runs", []):
        tier = _tier(pool)
        if tier and tier not in out:
            out[tier] = pool
    return out


def _earn_step(tau: dict, syn: dict, after: int | None) -> dict | None:
    """How to earn standing directly today (Fornax bounties), picking the bounty level that
    also drops what the next rank-up is short of."""
    t = syn.get("tonight") or {}
    source = t.get("standing_from")
    if not source or after == 0:
        return None
    tiers = _bounty_tiers(tau)
    needs = _rank_needs(syn)
    # the earliest rank-up that is short of a card wins, then the better chance
    pick, why = None, None
    for tier, pool in sorted(tiers.items()):
        for rot in pool.get("rotations", []):
            for d in rot.get("drops", []):
                _qty, name = _split(d["name"])
                if name not in needs:
                    continue
                key = (min(needs[name]), -(d["chance"] or 0))
                if why is None or key < why[0]:
                    pick, why = tier, (key, d)
    if pick:
        rank, d = why[0][0], why[1]
        detail = (
            f"Pick level {pick}: {_pct(d['chance'])} a bounty for {d['name']}, which rank {rank} asks for."
        )
    elif tiers:
        pick = max(tiers, key=lambda k: int(k.split("-")[0]))
        detail = f"Pick the highest level you can clear (level {pick} pays the most); the Steel Path tier pays more."
    else:
        detail = None
    items = []
    est = (t.get("bounty_standing") or {}).get(pick) if pick else None
    if est and after:
        n = math.ceil(after / int(est))
        items.append(
            f"Third-party guides put a full level {pick} bounty at about {_num(int(est))} standing: "
            f"about {n} bount{'y' if n == 1 else 'ies'} for today."
        )
    amount = f"the other {_num(after)}" if after else "standing"
    return _step(f"Earn {amount} today: run {source}", detail, items)


def _farm_step(tau: dict, syn: dict, after: int | None, steel_path_open: bool) -> dict | None:
    """Turn-in items to collect: the only standing source for some syndicates, and the way
    to keep going once today's limit is reached."""
    needs = _rank_needs(syn)

    def order(src: dict) -> tuple:
        ranks = [r for n in _wanted(src, needs) for r in needs[n]]
        # what a rank-up is short of first (the next rank before later ones), then standing
        return (min(ranks) if ranks else 99, -src["standing"])

    sources = sorted(turn_in_sources(tau, syn), key=order)[:3]
    if not sources:
        return None
    t = syn.get("tonight") or {}
    things = "cards" if t.get("standing_from") else "specimens"
    items = [_source_line(s, needs) for s in sources]
    if steel_path_open and t.get("steel_path_note"):
        items.append(t["steel_path_note"])
    first = f"Sources of {things} a rank-up still needs come first." if _wanted(sources[0], needs) else ""
    if after == 0:
        cover, enough = _cover(syn, things)
        do = (
            f"Today's {syn['name']} limit is reached, and your spare {things} already fill tomorrow's"
            if enough
            else f"Today's {syn['name']} limit is reached: farm {things} for tomorrow"
        )
        keep = f"Standing past the limit is lost, but {things} keep until you turn them in."
        return _step(do, " ".join(x for x in (keep, cover, first) if x), items, "limit")
    if t.get("standing_from"):
        return _step(
            f"{things.capitalize()} from bounties: turn them in while today's limit has room, keep the rest",
            first or None,
            items,
        )
    fits = f"{_num(after)} more standing fits today; " if after else ""
    return _step(
        f"Farm {things}, then turn them in",
        f"{fits}{things} you can't turn in today keep. {first}".strip(),
        items,
    )


def _cover(syn: dict, things: str) -> tuple[str, bool]:
    """How far the spare turn-in items go tomorrow, and whether that already fills the day."""
    t = syn.get("tomorrow")
    if not t or not t.get("fits"):
        return "", False
    cover, fits = t["cover"], t["fits"]
    if cover >= fits:
        return (
            f"Your spare {things} cover all {_num(fits)} that fits tomorrow; more count for the days after.",
            True,
        )
    text = f"Your spare {things} cover {_num(cover)} of the {_num(fits)} that fits tomorrow: about {_num(fits - cover)} more fills it."
    nxt = syn.get("next") or {}
    short = nxt.get("standing_short") or 0
    if t.get("rank_up"):
        text += f" That reaches rank {t['rank_up']}."
    elif short and short < fits:
        text += f" Rank {nxt['rank']} is {_num(short)} away: about {_num(short - cover)} more for that."
    return text, False


def _shop_step(syn: dict) -> dict | None:
    shop = syn.get("shop") or {}
    price = int(shop.get("price") or 0)
    if not price or (shop.get("spare") or 0) < price:
        return None
    best = max((x for x in syn.get("standing_items", [])), key=lambda x: x["standing"], default=None)
    detail = (
        f"You hold {_num(shop['spare'])} {shop['currency']} beyond what later rank-ups ask for. "
        f"{shop['vendor']} sells each card for {_num(price)} {shop['currency']} ({shop.get('limit') or 'limited'})"
    )
    detail += f"; {best['name']} is {_num(best['standing'])} standing." if best else "."
    return _step(f"Turn spare {shop['currency']} into standing", detail)


def _summary(syn: dict) -> str:
    nxt = syn.get("next")
    head = f"Rank {syn['rank']} {syn.get('title') or ''}".strip()
    if not nxt:
        return f"{head}: top rank."
    if nxt.get("ready"):
        return f"{head}: rank {nxt['rank']} {nxt.get('title') or ''} is ready."
    days = nxt.get("days")
    when = f", about {days} day{'s' if days != 1 else ''} at the daily limit" if days else ""
    return f"{head}: {_num(nxt['standing_short'])} standing to rank {nxt['rank']} {nxt.get('title') or ''}{when}."


def syndicate_goal(tau: dict, syn: dict, steel_path_open: bool) -> dict:
    after = _after(syn)
    steps = [
        _turn_in_step(syn),
        *_shortfall_steps(syn),
        _later_step(syn),
        _earn_step(tau, syn, after),
        _farm_step(tau, syn, after, steel_path_open),
        _shop_step(syn),
    ]
    return {
        "id": syn["tag"],
        "title": f"Max {syn['name']}",
        "summary": _summary(syn),
        "steps": [s for s in steps if s],
    }


def _sacrifice_names(tau: dict) -> set[str]:
    return {x["name"] for s in tau.get("syndicates", []) for x in (s.get("next") or {}).get("sacrifice", [])}


def _gear_chance(pool: dict, skip: set[str]) -> tuple[float, str | None, list[dict]]:
    """Best rotation by the summed chance of needed gear (rank-up items left out)."""
    best = (0.0, None, [])
    for rot in pool.get("rotations", []):
        drops = [d for d in rot.get("drops", []) if d.get("need") and _split(d["name"])[1] not in skip]
        total = sum(d["chance"] or 0 for d in drops)
        if total > best[0]:
            best = (total, rot["rotation"], drops)
    return best


def gear_goal(tau: dict) -> dict:
    skip = _sacrifice_names(tau)
    steps = []
    runs = []
    for pool in tau.get("runs", []):
        total, rot, drops = _gear_chance(pool, skip)
        if total:
            runs.append((total, pool, rot, drops))
    runs.sort(key=lambda r: -r[0])
    if runs:
        lines = []
        for _total, pool, rot, drops in runs[:3]:
            where = _label(pool) + (f", rotation {rot}" if rot and len(rot) == 1 else "")
            lines.append(where + ": " + ", ".join(f"{d['name']} {_pct(d['chance'])}" for d in drops))
        steps.append(
            _step("Run these for the gear you're missing", "Best first, by the chance per run.", lines)
        )
    groups: dict[tuple, dict] = {}
    for pool in tau.get("enemies", []):
        total, _rot, drops = _gear_chance(pool, skip)
        if total:
            key = (tuple(sorted(d["name"] for d in drops)), round(total, 3))
            g = groups.setdefault(key, {"total": total, "names": [], "drops": key[0]})
            g["names"].append(pool["place"])
    kills = sorted(groups.values(), key=lambda g: -g["total"])[:2]
    if kills:
        steps.append(
            _step(
                "Or kill these",
                "Chance per kill for one of the mods you lack.",
                [
                    f"{', '.join(g['names'])}: {_pct(g['total'])} a kill ({', '.join(g['drops'])})"
                    for g in kills
                ],
            )
        )
    items = [i for i in tau.get("items", []) if i.get("need")]
    vendor = [i for i in items if i.get("best") and "standing" in i["best"]]
    market = [
        i
        for i in items
        if i not in vendor
        and i.get("slug")
        and i.get("category") == "Mod"
        and "drops mod" in (i.get("best") or "")
    ]
    if market:
        steps.append(
            _step(
                f"Buy the rare mod drops on warframe.market ({len(market)})",
                "They drop at well under 1% a kill. Check market prices under Every new Tau item.",
                [", ".join(i["name"] for i in market)],
            )
        )
    if vendor:
        steps.append(
            _step(
                "Buy these with syndicate standing", None, [f"{i['name']} from {i['best']}" for i in vendor]
            )
        )
    relic = [i for i in items if i.get("parts")]
    if relic:
        lines = []
        for i in relic:
            parts = [p for p in i["parts"] if p.get("short") is None or p.get("short")]
            srcs = [
                f"{p['name'].removeprefix(i['name'] + ' ')} ({p['sources'][0]['where']})"
                for p in parts
                if p.get("sources")
            ]
            lines.append(f"{i['name']}: " + (", ".join(srcs) if srcs else i.get("best") or "source unknown"))
        steps.append(
            _step("Open relics for the Tau-era Primes", "Each part and the relic it comes from.", lines)
        )
    left = len(items)
    return {
        "id": "gear",
        "title": "New gear",
        "summary": f"{left} new Tau item{'s' if left != 1 else ''} still to get."
        if left
        else "You have every new Tau item.",
        "steps": steps,
    }


def mastery_goal(tau: dict, report: Report, steel_path_open: bool) -> dict:
    steps, mp = [], 0
    if tau.get("quest_done"):
        nodes = tau_units(report, "starchart")
        if nodes:
            mp += sum(u.mastery for u in nodes)
            steps.append(
                _step(
                    f"Clear {len(nodes)} Tau node{'s' if len(nodes) != 1 else ''}: {_num(sum(u.mastery for u in nodes))} MP",
                    "Each Fornax and Perita node is 1,000 MP the first time.",
                    [u.label for u in nodes],
                    "quick",
                )
            )
        if steel_path_open:
            sp = tau_units(report, "steel_path")
            if sp:
                mp += sum(u.mastery for u in sp)
                steps.append(
                    _step(
                        f"Clear them on the Steel Path: {_num(sum(u.mastery for u in sp))} MP",
                        "1,000 MP each again. The Hokra Brothers hunt you there and drop arcanes.",
                        [u.label for u in sp],
                    )
                )
    items = tau.get("items", [])
    level = [i for i in items if i.get("status") == "Owned" and i.get("category") not in NO_MASTERY]
    if level:
        steps.append(_step("Level to 30", "Owned but not mastered yet.", [i["name"] for i in level]))
    get = [i for i in items if i.get("need") and i.get("category") not in NO_MASTERY]
    if get:
        lines = [
            f"{i['name']}: parts from relics (see New gear)"
            if i.get("parts")
            else (f"{i['name']} from {i['best']}" if i.get("best") else i["name"])
            for i in get
        ]
        steps.append(_step("Get and level", None, lines))
    summary = (
        f"About {_num(mp)} MP from Tau nodes, plus the items below."
        if mp
        else "Tau nodes are done; items below."
    )
    return {"id": "mastery", "title": "Mastery", "summary": summary, "steps": steps}


def tonight_goal(tau: dict, goals: dict[str, dict], steel_path_open: bool) -> dict:
    """A mix for an evening: quick turn-ins and mastery first, then standing while there is
    room today, then gear once every limit is reached."""
    steps = []
    syns = tau.get("syndicates", [])
    for syn in syns:
        s = _turn_in_step(syn)
        if s:
            steps.append(s)
    for syn in syns:
        steps += [s for s in _shortfall_steps(syn) if any(i.startswith("Or buy") for i in s["items"])]
    steps += [s for s in (_hold_step(syn) for syn in syns) if s]
    m = goals.get("mastery") or {}
    steps += [s for s in m.get("steps", []) if s.get("flag") == "quick"]
    room = False
    for syn in syns:
        after = _after(syn)
        room = room or after != 0
        # with room today: earn standing; at the limit: farm turn-in items for tomorrow
        s = _earn_step(tau, syn, after) or _farm_step(tau, syn, after, steel_path_open)
        if s:
            steps.append(s)
    g = (goals.get("gear") or {}).get("steps") or []
    if g:
        first = dict(g[0])
        first["do"] = (
            ("Every standing limit is reached: " if not room else "Then, for gear: ")
            + first["do"][0].lower()
            + first["do"][1:]
        )
        steps.append(first)
    return {
        "id": "tonight",
        "title": "Best mix",
        "summary": "Quick turn-ins and mastery first, then standing while today's limits have room, then gear.",
        "steps": steps,
    }


def build_goals(tau: dict, report: Report, steel_path_open: bool = False) -> dict:
    if not tau.get("available"):
        return {}
    status = [
        {
            "name": s["name"],
            "rank": s["rank"],
            "title": s.get("title"),
            "left": s.get("daily_left"),
            "cap": s.get("daily_cap"),
            "after": _after(s),
        }
        for s in tau.get("syndicates", [])
    ]
    if tau.get("quest_done") is False:
        quest = _step(
            "Play the Tau quest",
            "It opens Fornax, Perita and both syndicates; every goal here starts after it.",
        )
        return {
            "status": status,
            "goals": [{"id": "tonight", "title": "Best mix", "summary": "", "steps": [quest]}],
        }
    goals = {s["tag"]: syndicate_goal(tau, s, steel_path_open) for s in tau.get("syndicates", [])}
    goals["gear"] = gear_goal(tau)
    goals["mastery"] = mastery_goal(tau, report, steel_path_open)
    order = [tonight_goal(tau, goals, steel_path_open), *goals.values()]
    return {"status": status, "goals": order}
