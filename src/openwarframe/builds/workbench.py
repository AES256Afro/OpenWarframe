"""Build workbench: a build placed by hand, slot by slot, judged by the same models as the
suggested builds (builds.frames for Warframes, builds.search and builds.damage for weapons).

What it adds on top of those models:

- **Slots and polarity.** A mod in a slot of its own polarity drains half, rounded up; in a slot
  of another polarity 25% more, rounded up (wiki Polarity, edited 2026-10-13). An aura adds its
  drain as capacity: double in a matching slot, as listed in an unpolarized one, 80% rounded
  down in another polarity (wiki Aura, read 2026-12-05). Mods without a polarity (Universal)
  drain as listed anywhere; the wiki doesn't say otherwise.
- **Goals.** What the build is for. A Warframe goal multiplies the weights ``frames.weights_for``
  gives each stat (how many of your abilities use it); a weapon goal sets the enemy level the
  damage model judges against. The numbers are in ``GOALS`` and docs/BUILDS.md; what a goal
  can't judge is listed with it and shown in the app.
- **Points.** A Warframe build scores 100 x the ``frames.score`` sum (weight x ln(stat)), so one
  point is about 1% more of a stat that counts once. A weapon scores its effective damage per
  second against the goal's enemy (``Result.effective_dps``); changes are shown in percent.
- **Ranking a slot.** Every mod that can go in the slot is tried there, with the rest of the
  build as it is, and sorted by how much it changes the score, each with the stat changes
  behind it.
- **Saved builds.** Named loadouts (a Warframe and up to three weapons) kept in builds.json in
  the data folder, written crash-safe.
"""

from __future__ import annotations

import base64
import json
import math
import re
import secrets
import sqlite3
import threading
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import arcanes as arc
from . import frames as fr
from . import incarnon as inc
from .damage import best_order, evaluate, tau_note
from .enemy import enemy_for
from .mods import SKIP_PATHS, GunMod, fits, load_gun_mods, riven_mod
from .search import (
    CAPACITY as GUN_CAPACITY,
)
from .search import (
    SLOTS,
    STANCE_CAPACITY,
    Pick,
    _arcane_triggers,
    _pick_arcane,
    _picks_in_element_order,
    _why,
    clash,
    search,
    totals_for,
)
from .weapons import Gun, load_gun

# -- polarity --------------------------------------------------------------------------------

POLARITIES = {
    "": "None",
    "AP_ATTACK": "Madurai",
    "AP_DEFENSE": "Vazarin",
    "AP_TACTIC": "Naramon",
    "AP_POWER": "Zenurik",
    "AP_WARD": "Unairu",
    "AP_PRECEPT": "Penjaga",
    "AP_UMBRA": "Umbra",
    "AP_ANY": "Any (Aura Forma)",
}
NEUTRAL = {None, "", "AP_UNIVERSAL", "AP_ANY"}  # a mod polarity that neither matches nor clashes


def slot_drain(drain: int, mod_pol: str | None, slot_pol: str | None) -> int:
    """Capacity a mod uses in a slot (wiki Polarity): matching halves it, rounded up; another
    polarity adds 25%, rounded up; an unpolarized slot or a mod without polarity: as listed."""
    if drain <= 0 or not slot_pol or mod_pol in NEUTRAL:
        return drain
    if slot_pol == mod_pol or slot_pol == "AP_ANY":
        return math.ceil(drain / 2)
    return math.ceil(drain * 1.25)


def aura_bonus(drain: int, mod_pol: str | None, slot_pol: str | None) -> int:
    """Capacity an aura adds (wiki Aura): double its drain in a matching slot, as listed in an
    unpolarized one, 80% rounded down in another polarity."""
    d = abs(drain)
    if not slot_pol or mod_pol in NEUTRAL and slot_pol != "AP_ANY":
        return d
    if slot_pol == mod_pol or slot_pol == "AP_ANY":
        return 2 * d
    return math.floor(d * 0.8)


def match_word(mod_pol: str | None, slot_pol: str | None) -> str:
    if not slot_pol or mod_pol in NEUTRAL and slot_pol != "AP_ANY":
        return "unpolarized" if not slot_pol else "no polarity"
    return "matching" if slot_pol in (mod_pol, "AP_ANY") else "other polarity"


# -- goals -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Goal:
    key: str
    label: str
    summary: str
    # Warframes: multiplies the weight frames.weights_for gives each stat
    strength: float = 1.0
    duration: float = 1.0
    range: float = 1.0
    efficiency: float = 1.0
    survivability: float = 1.0
    level: str = "sp"  # weapons: the enemy level the damage model judges against
    not_judged: tuple[str, ...] = ()


ALWAYS_NOT_JUDGED = (
    "How much an ability gains from a stat: the data says an ability uses Strength, Duration or "
    "Range, not by how much, so a damage ability and a buff count the same. Tick the abilities you cast.",
    "Mods and arcanes that trigger on something (being hit, on kill, while aiming, Adaptation, "
    "Rolling Guard) show their text but add nothing to the score.",
)
GOALS: dict[str, Goal] = {
    g.key: g
    for g in (
        Goal(
            "balanced",
            "Balanced (any mission)",
            "Every stat counts as your abilities use it; some survivability; weapons against level 135 "
            "Steel Path enemies.",
        ),
        Goal(
            "sp_survival",
            "Steel Path survival and endurance",
            "Long missions against level 135 enemies: staying alive counts most, then energy (Efficiency) "
            "and how long abilities last (Duration).",
            duration=1.25,
            efficiency=1.5,
            survivability=2.5,
            not_judged=(
                "Health and energy regained over time, and how long crowd control keeps enemies off you.",
            ),
        ),
        Goal(
            "fast_clear",
            "Fast clears (exterminate, capture)",
            "Reaching many enemies counts most (Range); Duration matters less because fights are short; "
            "less survivability; weapons against level 35 enemies.",
            duration=0.75,
            range=1.5,
            survivability=0.5,
            level="normal",
            not_judged=(
                "Movement speed and parkour.",
                "How many enemies one cast or shot reaches (area, punch through, chains): weapons are "
                "judged on one enemy.",
            ),
        ),
        Goal(
            "defense",
            "Defense and interception (hold a point)",
            "Abilities that last and cover the point (Duration, Range, Efficiency), and enough "
            "survivability to stay on it.",
            duration=1.25,
            range=1.25,
            efficiency=1.25,
            survivability=1.5,
            not_judged=("Protecting the objective itself, beyond the abilities you tick.",),
        ),
        Goal(
            "eximus",
            "Eximus-heavy (Steel Path, Eximus strongholds)",
            "Strength counts more, for ability damage and crowd control against tougher units; more "
            "survivability; weapons against level 135 enemies.",
            strength=1.5,
            survivability=2.0,
            not_judged=(
                "Overguard and Eximus auras: the enemy model has no overguard, so weapons are judged "
                "on the unit's health, shields and armor.",
            ),
        ),
        Goal(
            "boss",
            "Boss and single target",
            "Strength counts more and Range less (one target); survivability for a long fight; weapons "
            "against one level 135 enemy.",
            strength=1.5,
            range=0.5,
            survivability=1.5,
            not_judged=(
                "Boss phases, damage caps, invulnerability windows and weak points other than the head.",
            ),
        ),
    )
}
TEAMS = {  # solo: no squadmates' energy, healing or revives
    "solo": {"survivability": 1.5, "efficiency": 1.25},
    "squad": {},
}
TEAM_LABELS = {"solo": "Solo", "squad": "In a squad"}
TEAM_NOTE = {
    "solo": "Solo: survivability x1.5 and Efficiency x1.25, since no squadmate brings energy, healing or revives.",
    "squad": "In a squad: what your aura and abilities give squadmates isn't counted.",
}


def goal_of(key: str | None) -> Goal:
    return GOALS.get(str(key or ""), GOALS["balanced"])


def goal_weights(frame: fr.Frame, abilities: list[int] | None, goal: Goal, team: str) -> fr.Weights:
    """frames.weights_for (survivability 1.0, "some"), times the goal's and the team's multipliers."""
    w = fr.weights_for(frame, abilities, "some")
    t = TEAMS.get(team, {})
    for k in ("strength", "duration", "range", "efficiency", "survivability"):
        setattr(w, k, getattr(w, k) * getattr(goal, k) * t.get(k, 1.0))
    return w


def goals_payload() -> list[dict]:
    return [
        {
            "key": g.key,
            "label": g.label,
            "summary": g.summary,
            "weights": {
                k: getattr(g, k) for k in ("strength", "duration", "range", "efficiency", "survivability")
            },
            "level": g.level,
            "not_judged": [*g.not_judged, *ALWAYS_NOT_JUDGED],
        }
        for g in GOALS.values()
    ]


# -- shared helpers --------------------------------------------------------------------------

_TAG = re.compile(r"<[^>]+>")
STAT_LABEL = {
    "strength": "Strength",
    "duration": "Duration",
    "range": "Range",
    "efficiency": "Efficiency",
    "survivability": "Survivability",
    "health": "Health",
    "armor": "Armor",
    "shields": "Shields",
    "energy": "Energy",
    "casting": "Casting speed",
}


def _text(lines: list) -> str:
    out = []
    for raw in lines:
        for line in str(raw).replace("\r", "").split("\n"):
            line = _TAG.sub("", line).strip()
            if line and line not in out:
                out.append(line)
    return " ".join(out)


def _int(v, default: int = 0, lo: int = 0, hi: int = 99) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _str(v, n: int = 200) -> str:
    return str(v or "")[:n]


def _pol(v) -> str:
    v = str(v or "")
    return v if v in POLARITIES else ""


def _slot(raw) -> dict | None:
    """One slot from the page or an imported build: {id, rank, pol}; anything else is dropped."""
    if not isinstance(raw, dict):
        return None
    return {
        "id": _str(raw.get("id"), 300),
        "rank": _int(raw.get("rank"), 0, 0, 30),
        "pol": _pol(raw.get("pol")),
    }


def clean_spec(kind: str, spec) -> dict:
    """A build spec with only known keys and sane values (it can come from an imported text)."""
    spec = spec if isinstance(spec, dict) else {}
    slots = spec.get("slots") if isinstance(spec.get("slots"), list) else []
    slots = [_slot(s) or {"id": "", "rank": 0, "pol": ""} for s in slots[:SLOTS]]
    slots += [{"id": "", "rank": 0, "pol": ""} for _ in range(SLOTS - len(slots))]
    out: dict = {"slots": slots, "exilus": _slot(spec.get("exilus")) or {"id": "", "rank": 0, "pol": ""}}
    if kind == "frame":
        out["aura"] = _slot(spec.get("aura")) or {"id": "", "rank": 0, "pol": ""}
        arcs = spec.get("arcanes") if isinstance(spec.get("arcanes"), list) else []
        out["arcanes"] = [
            {"id": _str(a.get("id"), 300), "rank": _int(a.get("rank"), 0, 0, 10)}
            for a in arcs[: arc.SLOTS]
            if isinstance(a, dict)
        ]
        shards = spec.get("shards") if isinstance(spec.get("shards"), list) else []
        out["shards"] = [s if s in fr.SHARD_STATS else "" for s in (str(x) for x in shards[: fr.SHARD_SLOTS])]
        out["tauforged"] = bool(spec.get("tauforged"))
        ab = spec.get("abilities")
        out["abilities"] = (
            sorted({_int(k, 0, 0, 9) for k in ab if str(k).isdigit()}) if isinstance(ab, list) else []
        )
        out["reactor"] = spec.get("reactor") is not False
    else:
        riven = spec.get("riven") if isinstance(spec.get("riven"), dict) else {}
        out["riven"] = {"text": _str(riven.get("text"), 400), "drain": _int(riven.get("drain"), 18, 8, 26)}
        out["arcane"] = _str(spec.get("arcane"), 120)
        incs = spec.get("incarnon") if isinstance(spec.get("incarnon"), dict) else {}
        perks = incs.get("perks") if isinstance(incs.get("perks"), dict) else {}
        mode = str(incs.get("mode") or "")
        out["incarnon"] = {
            "mode": mode if mode in ("", "off", "normal", "form") else "",
            "perks": {str(_int(k, 0, 0, 9)): _str(v, 80) for k, v in list(perks.items())[:6] if v},
        }
        ctx = spec.get("context") if isinstance(spec.get("context"), dict) else {}
        level = str(ctx.get("level") or "")
        out["context"] = {
            "target": _str(ctx.get("target"), 40),
            "level": level if level in ("", "none", "normal", "sp") else "",
            "aim": "head" if ctx.get("aim") == "head" else "body",
            "attack": "heavy" if ctx.get("attack") == "heavy" else "normal",
            "combo": max(1.0, min(12.0, _float(ctx.get("combo"), 12.0))),
            "xstatus": max(0.0, min(16.0, _float(ctx.get("xstatus"), 0.0))),
            "stripped": bool(ctx.get("stripped")),
            "stacks": ctx.get("stacks") is not False,
        }
        stance = str(spec.get("stance") or "match")
        out["stance"] = stance if stance in ("match", "plain", "none") else "match"
        out["catalyst"] = spec.get("catalyst") is not False
    return out


def _float(v, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _diff_text(before: float, after: float, pct: bool = True) -> str:
    if pct:
        return f"{round(before * 100)}% to {round(after * 100)}%"
    return f"{before:,.0f} to {after:,.0f}"


# -- Warframes -------------------------------------------------------------------------------


@dataclass
class FrameCatalog:
    frame: fr.Frame
    mods: dict[str, fr.FrameMod] = field(default_factory=dict)
    polarity: dict[str, str | None] = field(default_factory=dict)
    rarity: dict[str, str] = field(default_factory=dict)
    arcanes: dict[str, arc.Arcane] = field(default_factory=dict)


def frame_catalog(conn: sqlite3.Connection, uid: str) -> FrameCatalog:
    """Every Warframe mod and aura (also ones the model can't score), the frame's augments, and
    the Warframe arcanes."""
    frame = fr.load_frame(uid)
    cat = FrameCatalog(frame)
    own_augments = fr.base_frame(frame.name)
    seen: set[str] = set()
    rows = conn.execute("SELECT unique_name, name, data FROM item WHERE category = 'Mod' ORDER BY name")
    for muid, name, data in rows:
        if any(p in muid for p in SKIP_PATHS) or ("/Expert/" in muid and not name.startswith("Primed ")):
            continue
        try:
            d = json.loads(data or "{}")
        except ValueError:
            continue
        kind, compat = d.get("type"), d.get("compatName")
        levels = d.get("levelStats") or []
        if not levels:
            continue
        stats = [list(x.get("stats") or []) for x in levels]
        aura = kind == "AURA"
        augment = None
        if kind == "WARFRAME" and compat == own_augments:
            m = fr._AUGMENT.match(" ".join(stats[-1]))
            if not m:
                continue
            augment = m["ability"].strip()
        elif not (aura or (kind == "WARFRAME" and compat in ("WARFRAME", None))):
            continue
        if name in seen:
            continue
        seen.add(name)
        cat.mods[muid] = fr.FrameMod(
            muid,
            name,
            int(d.get("baseDrain") or 0),
            int(d.get("fusionLimit") or 0),
            stats,
            name if augment else fr.frame_exclusive_key(name),
            utility=bool(d.get("isUtility")),
            aura=aura,
            augment_for=augment,
            text=_text(stats[-1]),
        )
        cat.polarity[muid] = d.get("polarity")
        cat.rarity[muid] = str(d.get("rarity") or "")
    for a in arc.load_frame_arcanes(conn):
        cat.arcanes[a.unique_name] = a
    return cat


def _owned_rank(owned: dict[str, int] | None, uid: str, max_rank: int) -> int | None:
    if owned is None or uid not in owned:
        return None
    return min(int(owned[uid]), max_rank)


def frame_catalog_payload(cat: FrameCatalog, owned: dict[str, int] | None) -> dict:
    f = cat.frame

    def row(m: fr.FrameMod) -> dict:
        return {
            "id": m.unique_name,
            "name": m.name,
            "max_rank": m.max_rank,
            "drain": abs(m.base_drain),
            "polarity": cat.polarity.get(m.unique_name),
            "rarity": cat.rarity.get(m.unique_name, ""),
            "aura": m.aura,
            "exilus": m.utility,
            "augment": m.augment_for,
            "counts": bool(m.stats()),
            "text": m.text,
            "owned": _owned_rank(owned, m.unique_name, m.max_rank),
        }

    return {
        "kind": "frame",
        "id": f.unique_name,
        "name": f.name,
        "base": {"health": f.health, "shields": f.shields, "armor": f.armor, "energy": f.energy},
        "abilities": [
            {
                "key": a["key"],
                "name": a["ability"],
                "strength": a["strength"],
                "duration": a["duration"],
                "range": a["range"],
                "channeled": a.get("channeled", False),
                "energy": a.get("energy", 0),
            }
            for a in f.abilities
        ],
        "mods": sorted((row(m) for m in cat.mods.values()), key=lambda r: r["name"]),
        "arcanes": [
            {
                "id": a.unique_name,
                "name": a.name,
                "max_rank": a.max_rank,
                "scored": a.scored(),
                "text": a.text(),
                "owned": _owned_rank(owned, a.unique_name, a.max_rank),
            }
            for a in cat.arcanes.values()
        ],
        "shards": [
            {"key": k, "color": v[0], "label": STAT_LABEL.get(k, k), "value": v[2]}
            for k, v in fr.SHARD_STATS.items()
        ],
        "slots": SLOTS,
        "capacity": fr.CAPACITY,
        "owned_known": owned is not None,
    }


@dataclass
class _Placed:
    slot: str  # "aura", "exilus", "1".."8"
    mod: fr.FrameMod
    rank: int
    pol: str
    counted: bool = True
    problem: str = ""


def _frame_place(
    cat: FrameCatalog, spec: dict, owned: dict[str, int] | None
) -> tuple[list[_Placed], list[str]]:
    """The mods in the spec's slots, checked: wrong slot kinds and variants of one mod aren't
    counted, with the reason."""
    placed: list[_Placed] = []
    issues: list[str] = []
    order = [
        ("aura", spec["aura"]),
        *((str(i + 1), s) for i, s in enumerate(spec["slots"])),
        ("exilus", spec["exilus"]),
    ]
    keys: dict[str, str] = {}
    for slot, s in order:
        if not s["id"]:
            continue
        m = cat.mods.get(s["id"])
        if m is None:
            issues.append(f"{_slot_name(slot)}: that mod isn't a Warframe mod in the game data; left out.")
            continue
        p = _Placed(slot, m, min(s["rank"], m.max_rank), s["pol"])
        if slot == "aura" and not m.aura:
            p.counted, p.problem = False, "only an aura goes in the aura slot"
        elif slot != "aura" and m.aura:
            p.counted, p.problem = False, "auras go in the aura slot"
        elif slot == "exilus" and not m.utility:
            p.counted, p.problem = False, "this mod can't go in the Exilus slot"
        elif m.exclusive in keys:
            p.counted, p.problem = False, f"can't be equipped with {keys[m.exclusive]} (variants of one mod)"
        if p.counted:
            keys[m.exclusive] = m.name
        else:
            issues.append(f"{_slot_name(slot)}: {m.name} isn't counted: {p.problem}.")
        if owned is not None:
            have = _owned_rank(owned, m.unique_name, m.max_rank)
            if have is None:
                issues.append(f"{_slot_name(slot)}: you don't have {m.name}.")
            elif have < p.rank:
                issues.append(f"{_slot_name(slot)}: you have {m.name} at rank {have}, not {p.rank}.")
        placed.append(p)
    return placed, issues


def _slot_name(slot: str) -> str:
    return {"aura": "Aura slot", "exilus": "Exilus slot"}.get(slot, f"Slot {slot}")


def _frame_capacity(cat: FrameCatalog, placed: list[_Placed], reactor: bool) -> dict:
    base = fr.CAPACITY if reactor else fr.CAPACITY // 2
    aura = next((p for p in placed if p.slot == "aura" and p.counted), None)
    bonus = (
        aura_bonus(aura.mod.drain(aura.rank), cat.polarity.get(aura.mod.unique_name), aura.pol) if aura else 0
    )
    rows, used = [], 0
    for p in placed:
        if p.slot == "aura":
            continue
        listed = p.mod.drain(p.rank)
        mp = cat.polarity.get(p.mod.unique_name)
        d = slot_drain(listed, mp, p.pol)
        used += d
        rows.append({"slot": p.slot, "listed": listed, "drain": d, "match": match_word(mp, p.pol)})
    total = base + bonus
    out = {"base": base, "aura": bonus, "total": total, "used": used, "left": total - used, "slots": rows}
    out["forma"] = _forma_hint(cat.polarity, placed, total - used) if used > total else []
    return out


def _forma_hint(polarity: dict, placed: list[_Placed], left: int) -> list[dict]:
    """Slots to polarize (most capacity saved first) until the build fits; empty if it can't."""
    options = []
    for p in placed:
        mp = polarity.get(p.mod.unique_name)
        if p.slot == "aura" or mp in NEUTRAL:
            continue
        listed = p.mod.drain(p.rank)
        now, best = slot_drain(listed, mp, p.pol), math.ceil(listed / 2)
        if now > best:
            options.append(
                {"slot": p.slot, "polarity": mp, "name": POLARITIES.get(mp, mp), "saves": now - best}
            )
    out = []
    for o in sorted(options, key=lambda o: -o["saves"]):
        if left >= 0:
            break
        out.append(o)
        left += o["saves"]
    return out if left >= 0 else []


def _frame_terms(w: fr.Weights, t: dict, base_ehp: float) -> dict[str, float]:
    """The parts of frames.score, in points (x100)."""
    return {
        "strength": 100 * w.strength * math.log(max(fr.FLOOR, t["strength"])),
        "duration": 100 * w.duration * math.log(max(fr.FLOOR, t["duration"])),
        "range": 100 * w.range * math.log(max(fr.FLOOR, t["range"])),
        "efficiency": 100 * w.efficiency * -math.log(t["energy_cost"]),
        "survivability": 100 * w.survivability * math.log(t["effective_health"] / base_ehp),
    }


@dataclass
class _FrameState:
    totals: dict
    terms: dict[str, float]
    score: float
    capacity: dict
    placed: list[_Placed]
    issues: list[str]
    arcane_rows: list[dict]
    shard_rows: list[dict]


def _frame_state(cat: FrameCatalog, spec: dict, w: fr.Weights, owned: dict[str, int] | None) -> _FrameState:
    frame = cat.frame
    placed, issues = _frame_place(cat, spec, owned)
    mods = [(p.mod, p.rank) for p in placed if p.counted]
    shards = [s for s in spec["shards"] if s]
    extra = fr.shard_effects(shards, spec["tauforged"])
    channeled = sum(
        1
        for a in frame.abilities
        if a.get("channeled") and (not spec["abilities"] or a["key"] in spec["abilities"])
    )
    picks, arcane_rows, seen = [], [], set()
    for a in spec["arcanes"]:
        if not a["id"]:
            continue
        x = cat.arcanes.get(a["id"])
        if x is None:
            issues.append("An arcane isn't a Warframe arcane in the game data; left out.")
            continue
        if x.name in seen:
            issues.append(f"Two copies of {x.name} can't be equipped; one is counted.")
            continue
        seen.add(x.name)
        r = min(a["rank"], x.max_rank)
        picks.append((x, r))
        if owned is not None:
            have = _owned_rank(owned, x.unique_name, x.max_rank)
            if have is None:
                issues.append(f"You don't have {x.name}.")
    t0 = fr.totals(frame, mods, extra)
    for x, r in picks:
        eff = arc.effects([(x, r)], t0["health"], channeled) if x.scored() else {}
        arcane_rows.append(
            {
                "id": x.unique_name,
                "name": x.name,
                "rank": r,
                "max_rank": x.max_rank,
                "scored": x.scored(),
                "text": x.text(r),
                "effect": eff,
            }
        )
    more = arc.effects(picks, t0["health"], channeled) if picks else {}
    for k, v in more.items():
        extra[k] = extra.get(k, 0.0) + v
    t = fr.totals(frame, mods, extra)
    base_ehp = fr.totals(frame, [])["effective_health"]
    terms = _frame_terms(w, t, base_ehp)
    cap = _frame_capacity(cat, placed, spec["reactor"])
    if cap["left"] < 0:
        issues.append(
            f"Over capacity by {-cap['left']}: "
            + (
                "polarize "
                + ", ".join(f"{_slot_name(o['slot']).lower()} to {o['name']}" for o in cap["forma"])
                + "."
                if cap["forma"]
                else "even with every slot polarized it doesn't fit; lower ranks or take a mod out."
            )
        )
    mult = 1.5 if spec["tauforged"] else 1.0
    shard_rows = [
        {
            "stat": s,
            "color": fr.SHARD_STATS[s][0],
            "value": fr.SHARD_STATS[s][2] * mult,
            "tauforged": spec["tauforged"],
        }
        for s in shards
    ]
    return _FrameState(t, terms, sum(terms.values()), cap, placed, issues, arcane_rows, shard_rows)


def _frame_mod_why(m: fr.FrameMod, rank: int, umbral: int) -> str:
    if m.augment_for:
        return f"{m.augment_for} augment: {m.text} (changes the ability; not scored)"
    stats = m.stats(rank)
    if not stats:
        return (m.text or "No effect the model reads") + " (not scored)"
    boost = fr.UMBRAL_SET[m.name][umbral] if m.name in fr.UMBRAL_SET else 1.0
    out = ", ".join(
        f"{'+' if v >= 0 else ''}{round(v * boost * 100)}% {STAT_LABEL.get(k, k)}" for k, v in stats.items()
    )
    if boost != 1.0:
        out += f" (Umbral set, {umbral} pieces)"
    return out


def evaluate_frame(
    cat: FrameCatalog,
    spec: dict,
    *,
    goal: str = "balanced",
    team: str = "squad",
    owned: dict[str, int] | None = None,
) -> dict:
    spec = clean_spec("frame", spec)
    g = goal_of(goal)
    w = goal_weights(cat.frame, spec["abilities"] or None, g, team)
    st = _frame_state(cat, spec, w, owned)
    base = fr.totals(cat.frame, [])
    umbral = sum(1 for p in st.placed if p.counted and p.mod.name in fr.UMBRAL_SET)
    cap_rows = {r["slot"]: r for r in st.capacity["slots"]}
    slots = []
    for p in st.placed:
        c = cap_rows.get(p.slot, {})
        slots.append(
            {
                "slot": p.slot,
                "id": p.mod.unique_name,
                "name": p.mod.name,
                "rank": p.rank,
                "max_rank": p.mod.max_rank,
                "polarity": cat.polarity.get(p.mod.unique_name),
                "slot_polarity": p.pol,
                "drain": c.get("drain"),
                "listed": c.get("listed"),
                "match": c.get("match")
                if p.slot != "aura"
                else match_word(cat.polarity.get(p.mod.unique_name), p.pol),
                "counted": p.counted,
                "problem": p.problem,
                "scored": p.counted and bool(p.mod.stats(p.rank)),
                "why": _frame_mod_why(p.mod, p.rank, umbral),
            }
        )
    used = [a for a in cat.frame.abilities if not spec["abilities"] or a["key"] in spec["abilities"]]
    return {
        "kind": "frame",
        "id": cat.frame.unique_name,
        "item": cat.frame.name,
        "goal": g.key,
        "team": team,
        "weights": dict(w.__dict__),
        "score": st.score,
        "terms": st.terms,
        "stats": st.totals,
        "base": base,
        "capacity": st.capacity,
        "slots": slots,
        "arcanes": st.arcane_rows,
        "shards": st.shard_rows,
        "issues": st.issues,
        "uses": [a["ability"] for a in used],
        "notes": [
            "Score in points: 100 x the sum of weight x ln(stat) for Strength, Duration and Range, weight x "
            "-ln(energy cost) for Efficiency and weight x ln(effective health / unmodded) for survivability. "
            "About 1 point is 1% more of a stat that counts once.",
            TEAM_NOTE.get(team, ""),
        ],
        "not_judged": [*g.not_judged, *ALWAYS_NOT_JUDGED],
    }


def _explain_terms(before: dict[str, float], after: dict[str, float], w: fr.Weights) -> list[str]:
    bits = []
    for k in sorted(after, key=lambda k: -abs(after[k] - before[k])):
        d = after[k] - before[k]
        if abs(d) < 0.05:
            continue
        weight = getattr(w, k)
        bits.append(f"{STAT_LABEL[k]} {'+' if d >= 0 else ''}{d:.1f} (weight {weight:g})")
    return bits


def _stat_changes(t0: dict, t1: dict) -> list[str]:
    out = []
    for k, label, pct in (
        ("strength", "Strength", True),
        ("duration", "Duration", True),
        ("range", "Range", True),
        ("efficiency", "Efficiency", True),
        ("effective_health", "Effective health", False),
        ("energy", "Energy", False),
    ):
        if abs(t1[k] - t0[k]) > 1e-6:
            out.append(f"{label} {_diff_text(t0[k], t1[k], pct)}")
    return out


def rank_frame_slot(
    cat: FrameCatalog,
    spec: dict,
    slot: str,
    *,
    goal: str = "balanced",
    team: str = "squad",
    owned: dict[str, int] | None = None,
    owned_only: bool = False,
    limit: int = 60,
) -> dict:
    """Every mod that can go in ``slot`` ("aura", "exilus", "1".."8"), tried there with the rest of
    the build as it is, best first; each with the point change and the stats behind it."""
    spec = clean_spec("frame", spec)
    g = goal_of(goal)
    w = goal_weights(cat.frame, spec["abilities"] or None, g, team)

    def get(sp: dict) -> dict:
        return (
            sp["aura"] if slot == "aura" else sp["exilus"] if slot == "exilus" else sp["slots"][int(slot) - 1]
        )

    if slot not in ("aura", "exilus") and not (slot.isdigit() and 1 <= int(slot) <= SLOTS):
        return {"error": "No such slot."}
    cur = get(spec)
    empty = json.loads(json.dumps(spec))
    get(empty).update(id="", rank=0)
    base = _frame_state(cat, empty, w, owned)
    now = _frame_state(cat, spec, w, owned) if cur["id"] else base
    others = {
        cat.mods[s["id"]].exclusive
        for s in [spec["aura"], *spec["slots"], spec["exilus"]]
        if s is not cur and s["id"] in cat.mods
    }
    rows, unscored = [], []
    for m in cat.mods.values():
        if (slot == "aura") != m.aura or (slot == "exilus" and not m.utility) or m.exclusive in others:
            continue
        have = _owned_rank(owned, m.unique_name, m.max_rank)
        if owned_only and owned is not None and have is None:
            continue
        rank = have if owned_only and have is not None else m.max_rank
        if not m.stats(rank) and not m.aura:
            unscored.append({"id": m.unique_name, "name": m.name, "text": m.text, "augment": m.augment_for})
            continue
        trial = json.loads(json.dumps(spec))
        get(trial).update(id=m.unique_name, rank=rank)
        st = _frame_state(cat, trial, w, owned)
        gain = st.score - base.score
        why = _frame_mod_why(m, rank, sum(1 for p in st.placed if p.counted and p.mod.name in fr.UMBRAL_SET))
        parts = _explain_terms(base.terms, st.terms, w)
        changes = _stat_changes(base.totals, st.totals)
        rows.append(
            {
                "id": m.unique_name,
                "name": m.name,
                "rank": rank,
                "owned": have,
                "points": gain,
                "vs_current": st.score - now.score,
                "fits": st.capacity["left"] >= 0,
                "capacity_left": st.capacity["left"],
                "current": m.unique_name == cur["id"],
                "effect": why,
                "changes": changes,
                "why": (
                    f"{'+' if gain >= 0 else ''}{gain:.1f} points for {g.label.lower()}"
                    + (": " + "; ".join(parts) if parts else "")
                    + (". " + ", ".join(changes) if changes else "")
                    + ("." if changes or parts else "")
                ),
                "aura_capacity": aura_bonus(m.drain(rank), cat.polarity.get(m.unique_name), cur["pol"])
                if m.aura
                else None,
            }
        )
    rows.sort(key=lambda r: (-round(r["points"], 6), not r["fits"], r["name"]))
    if slot == "aura":  # most auras help only the squad: same points, so the capacity they add decides
        rows.sort(key=lambda r: (-round(r["points"], 6), -(r["aura_capacity"] or 0), r["name"]))
    return {
        "slot": slot,
        "goal": g.key,
        "current": cur["id"] or None,
        "current_points": now.score - base.score,
        "rows": rows[:limit],
        "more": max(0, len(rows) - limit),
        "unscored": sorted(unscored, key=lambda r: r["name"])[:80],
        "headline": _headline(rows, cur["id"], g.label, "points"),
    }


def _headline(rows: list[dict], current: str, label: str, unit: str) -> str:
    """One plain sentence: what's best here and why it beats the next one and the current mod."""

    def amount(v: float) -> str:
        return f"{v:+.1f} points" if unit == "points" else f"{v * 100:+.1f}%"

    if not rows:
        return "No mod the model can score fits this slot."
    fitting = [r for r in rows if r.get("fits", True)]
    if not fitting:
        top = rows[0]
        return (
            f"Nothing fits the capacity left. With more capacity (Forma, or lower ranks elsewhere), "
            f"{top['name']} would be best here ({amount(top['points'])}, {top['effect']})."
        )
    best = fitting[0]
    if best["points"] <= 0 and not current:
        return "No mod that fits improves the build in this slot for this goal; leaving it empty is as good."

    s = f"Best here for {label.lower()}: {best['name']} ({amount(best['points'])}"
    s += f", {best['effect']})." if best.get("effect") else ")."
    if len(fitting) > 1:
        nxt = fitting[1]
        gap = best["points"] - nxt["points"]
        s += f" It beats {nxt['name']} by {amount(gap).lstrip('+')}"
        s += f" ({nxt['effect']})." if nxt.get("effect") else "."
    if current and not best["current"]:
        cur = next((r for r in rows if r["current"]), None)
        if cur:
            s += f" Your current mod, {cur['name']}, gives {amount(cur['points'])} here."
    elif best["current"]:
        s += " That's the mod already in this slot."
    return s


def optimize_frame(
    cat: FrameCatalog,
    spec: dict,
    *,
    goal: str = "balanced",
    team: str = "squad",
    owned: dict[str, int] | None = None,
    owned_only: bool = False,
    keep: bool = True,
    shard_kind: str = "",
) -> dict:
    """The best build for the goal (frames.search with the goal's weights). ``keep``: the mods,
    arcanes and shards already placed stay; only empty slots are filled. ``shard_kind``
    ("regular", "tauforged"): fill empty shard slots too."""
    spec = clean_spec("frame", spec)
    frame = cat.frame
    g = goal_of(goal)
    w = goal_weights(frame, spec["abilities"] or None, g, team)

    def rank_of(m) -> int | None:
        have = _owned_rank(owned, m.unique_name, m.max_rank)
        if owned_only and owned is not None:
            return have
        return m.max_rank

    if not keep:  # from scratch: polarities, abilities, Reactor and the Tauforged choice stay
        for x in [spec["aura"], *spec["slots"], spec["exilus"]]:
            x.update(id="", rank=0)
        spec["arcanes"], spec["shards"] = [], []
    placed, _ = _frame_place(cat, spec, owned)
    locked = [(p.mod, p.rank) for p in placed if p.counted and p.slot != "aura"]
    aura_p = next((p for p in placed if p.slot == "aura" and p.counted), None)
    pool = [
        (m, r)
        for m in cat.mods.values()
        if not m.aura and not m.augment_for and m.stats() and (r := rank_of(m)) is not None
    ]
    if aura_p:
        aura = (aura_p.mod, aura_p.rank)
    else:
        auras = [(m, r) for m in cat.mods.values() if m.aura and (r := rank_of(m)) is not None]
        aura = fr.pick_aura(frame, w, auras)
    fixed = [aura] if aura else []
    aura_pol = spec["aura"]["pol"] or (cat.polarity.get(aura[0].unique_name) if aura else "")
    bonus = aura_bonus(aura[0].drain(aura[1]), cat.polarity.get(aura[0].unique_name), aura_pol) if aura else 0
    capacity = (fr.CAPACITY if spec["reactor"] else fr.CAPACITY // 2) + bonus
    # arcanes and shards: the placed ones stay; empty arcane slots get the best scored ones
    channeled = sum(
        1
        for a in frame.abilities
        if a.get("channeled") and (not spec["abilities"] or a["key"] in spec["abilities"])
    )
    kept_arcanes = [
        (cat.arcanes[a["id"]], min(a["rank"], cat.arcanes[a["id"]].max_rank))
        for a in spec["arcanes"]
        if a["id"] in cat.arcanes
    ]
    shards = [s for s in spec["shards"] if s]
    tauforged = spec["tauforged"] or shard_kind == "tauforged"

    def dyn(picks):
        return lambda t: arc.effects(picks, t["health"], channeled) if picks else {}

    arcane_picks = list(kept_arcanes)
    chosen = fr.search(
        frame,
        w,
        pool,
        fixed=fixed,
        capacity=capacity,
        locked=locked,
        extra=fr.shard_effects(shards, tauforged),
        dynamic=dyn(arcane_picks),
    )
    for _ in range(2):  # mods, shards and arcanes depend on each other: alternate
        if not shards and shard_kind in ("regular", "tauforged"):
            shards = fr.best_shards(frame, w, [*chosen, *fixed], tauforged, None, dyn(arcane_picks))
        extra = fr.shard_effects(shards, tauforged)
        free = arc.SLOTS - len(kept_arcanes)
        if free > 0:
            from itertools import combinations

            names = {a.name for a, _ in kept_arcanes}
            options = [
                (a, r)
                for a in cat.arcanes.values()
                if a.scored() and a.name not in names and (r := rank_of(a)) is not None
            ]
            base_ehp = fr.totals(frame, [])["effective_health"]
            best = None
            for k in range(free, -1, -1):
                for combo in combinations(options, k):
                    picks = [*kept_arcanes, *combo]
                    sc = fr.score(frame, w, [*chosen, *fixed], base_ehp, extra, dyn(picks))
                    if best is None or sc > best[0] + 1e-12:
                        best = (sc, picks)
            arcane_picks = best[1] if best else list(kept_arcanes)
        chosen = fr.search(
            frame,
            w,
            pool,
            fixed=fixed,
            capacity=capacity,
            locked=locked,
            extra=extra,
            dynamic=dyn(arcane_picks),
        )
    # lay the result out: placed mods stay in their slots; new ones fill the empty slots
    out = json.loads(json.dumps(spec))
    if aura and not aura_p:
        out["aura"] = {"id": aura[0].unique_name, "rank": aura[1], "pol": spec["aura"]["pol"]}
    kept_ids = {p.mod.unique_name for p in placed if p.counted and p.slot != "aura"}
    new = [p for p in chosen if p[0].unique_name not in kept_ids]
    if not out["exilus"]["id"]:
        ex = fr.exilus_of(new)
        if ex:
            out["exilus"] = {"id": ex[0].unique_name, "rank": ex[1], "pol": spec["exilus"]["pol"]}
            new.remove(ex)
    # costliest new mods first, into the slots whose polarity matches them where possible
    new.sort(key=lambda p: -p[0].drain(p[1]))
    empty = [i for i, s in enumerate(out["slots"]) if not s["id"]]
    for m, r in new:
        if not empty:
            break
        want = cat.polarity.get(m.unique_name)
        i = next((i for i in empty if out["slots"][i]["pol"] == want), empty[0])
        empty.remove(i)
        out["slots"][i].update(id=m.unique_name, rank=r)
    out["arcanes"] = [{"id": a.unique_name, "rank": r} for a, r in arcane_picks]
    if shards and not [s for s in spec["shards"] if s]:
        out["shards"] = shards + [""] * (fr.SHARD_SLOTS - len(shards))
        out["tauforged"] = tauforged
    forma = 0
    if out["aura"]["id"] and not out["aura"]["pol"]:  # an aura pays off most in its own polarity
        out["aura"]["pol"] = cat.polarity.get(out["aura"]["id"]) or ""
        forma += bool(out["aura"]["pol"])
    st = _frame_state(
        cat, clean_spec("frame", out), goal_weights(frame, spec["abilities"] or None, g, team), owned
    )
    forma += _apply_forma(out, st.capacity["forma"])
    e = evaluate_frame(cat, out, goal=goal, team=team, owned=owned)
    return {"spec": out, "eval": e, "forma": forma}


def _apply_forma(spec: dict, hint: list[dict]) -> int:
    """Polarize the slots a capacity hint names; returns how many changed."""
    for o in hint:
        target = spec["exilus"] if o["slot"] == "exilus" else spec["slots"][int(o["slot"]) - 1]
        target["pol"] = o["polarity"]
    return len(hint)


# -- weapons ---------------------------------------------------------------------------------


@dataclass
class WeaponCatalog:
    gun: Gun
    mods: dict[str, GunMod]
    arcanes: list[arc.Arcane]
    incarnon: tuple | None  # incarnon.lookup result for this weapon's slot


def weapon_catalog(conn: sqlite3.Connection, uid: str) -> WeaponCatalog:
    gun = load_gun(conn, uid)
    mods = {m.unique_name: m for m in load_gun_mods(conn) if fits(m, gun.cls)}
    found = inc.lookup(gun.name)
    if found and found[1]["slot"] != gun.slot:
        found = None
    return WeaponCatalog(gun, mods, arc.load_weapon_arcanes(conn, gun.slot, gun.holster), found)


def weapon_catalog_payload(cat: WeaponCatalog, owned: dict[str, int] | None) -> dict:
    g = cat.gun
    rows = []
    for m in cat.mods.values():
        e = m.effect()
        rows.append(
            {
                "id": m.unique_name,
                "name": m.name,
                "max_rank": m.max_rank,
                "drain": m.base_drain,
                "polarity": m.polarity,
                "rarity": m.rarity,
                "exilus": m.utility,
                "counts": bool(e.stats or e.stacks),
                "text": _text(m.ranks[m.max_rank] if m.max_rank < len(m.ranks) else []),
                "owned": _owned_rank(owned, m.unique_name, m.max_rank),
            }
        )
    found = cat.incarnon
    return {
        "kind": "weapon",
        "id": g.unique_name,
        "name": g.name,
        "slot": g.slot,
        "melee": g.slot == "MELEE",
        "can_heavy": g.heavy_mult > 0,
        "mods": sorted(rows, key=lambda r: r["name"]),
        "arcanes": [
            {
                "id": a.unique_name,
                "name": a.name,
                "scored": a.name in arc.WEAPON_SCORED,
                "text": "\n".join(dict.fromkeys(a.text().split("\n"))),
                "owned": _owned_rank(owned, a.unique_name, a.max_rank),
            }
            for a in cat.arcanes
        ],
        "incarnon": (
            {
                "genesis": found[1]["genesis"],
                "can_form": inc.can_form(found[1]),
                "form_skip": found[1].get("form_skip"),
                "tiers": [
                    {
                        "tier": t,
                        "options": [
                            {"name": p["name"], "text": p["text"], "counted": bool(p["effect"])} for p in opts
                        ],
                    }
                    for t, opts in sorted(inc.tiers(found[1]).items())
                ],
            }
            if found
            else None
        ),
        "slots": SLOTS,
        "capacity": GUN_CAPACITY,
        "owned_known": owned is not None,
    }


@dataclass
class _WeaponState:
    gun: Gun
    enemy: object
    target: str | None
    stacks: bool
    picks: list[Pick]
    slot_of: list[str]  # slot name per pick
    placed_result: object
    best_result: object
    best_order: list[int]
    issues: list[str]
    capacity: dict
    arcane: arc.Arcane | None
    perks: dict[int, dict]
    mode: str
    riven_unused: list[str]


def _weapon_gun(cat: WeaponCatalog, spec: dict, goal: Goal) -> tuple[Gun, object, str | None, bool]:
    import copy

    gun = copy.deepcopy(cat.gun)
    ctx = spec["context"]
    gun.extra_status = ctx["xstatus"]
    gun.head = ctx["aim"] == "head"
    if gun.slot == "MELEE":
        gun.combo = ctx["combo"]
        gun.heavy = ctx["attack"] == "heavy" and gun.heavy_mult > 0
    target = ctx["target"] or None
    enemy = enemy_for(target, ctx["level"] or goal.level, ctx["stripped"])
    return gun, enemy, target, ctx["stacks"]


def _weapon_picks(
    cat: WeaponCatalog, spec: dict, owned: dict[str, int] | None
) -> tuple[list[Pick], list[str], list[str], list[str]]:
    picks: list[Pick] = []
    names: list[str] = []
    issues: list[str] = []
    unused: list[str] = []
    order = [*((str(i + 1), s) for i, s in enumerate(spec["slots"])), ("exilus", spec["exilus"])]
    for slot, s in order:
        if not s["id"]:
            continue
        if s["id"] == "riven":
            rv = riven_mod(spec["riven"]["text"], cat.gun.slot, spec["riven"]["drain"])
            if not rv:
                issues.append(f"{_slot_name(slot)}: type your Riven's stats to count it.")
                continue
            mod, unused = rv
            p = Pick(mod, mod.max_rank, mod.effect(), True)
        else:
            mod = cat.mods.get(s["id"])
            if mod is None:
                issues.append(f"{_slot_name(slot)}: that mod doesn't fit {cat.gun.name}; left out.")
                continue
            r = min(s["rank"], mod.max_rank)
            have = _owned_rank(owned, mod.unique_name, mod.max_rank)
            p = Pick(mod, r, mod.effect(r), None if owned is None else have is not None)
            if owned is not None and have is None:
                issues.append(f"{_slot_name(slot)}: you don't have {mod.name}.")
            elif have is not None and have < r:
                issues.append(f"{_slot_name(slot)}: you have {mod.name} at rank {have}, not {r}.")
        if slot == "exilus" and not p.mod.utility:
            issues.append(f"Exilus slot: {p.mod.name} isn't counted: it can't go in the Exilus slot.")
            continue
        other = next((q for q in picks if clash(q.mod, p.mod)), None)
        if other:
            issues.append(
                f"{_slot_name(slot)}: {p.mod.name} isn't counted: it can't be equipped with {other.mod.name}."
            )
            continue
        picks.append(p)
        names.append(slot)
    return picks, names, issues, unused


def _weapon_capacity(cat: WeaponCatalog, spec: dict, picks: list[Pick], slots: list[str]) -> dict:
    base = GUN_CAPACITY if spec["catalyst"] else GUN_CAPACITY // 2
    stance = (
        {"match": STANCE_CAPACITY, "plain": STANCE_CAPACITY // 2, "none": 0}[spec["stance"]]
        if cat.gun.slot == "MELEE"
        else 0
    )
    pols = {str(i + 1): s["pol"] for i, s in enumerate(spec["slots"])} | {"exilus": spec["exilus"]["pol"]}
    rows, used = [], 0
    for p, slot in zip(picks, slots, strict=True):
        listed = p.mod.drain(p.rank)
        mp = p.mod.polarity if p.mod.unique_name != "riven" else None
        d = slot_drain(listed, mp, pols.get(slot))
        used += d
        rows.append({"slot": slot, "listed": listed, "drain": d, "match": match_word(mp, pols.get(slot))})
    total = base + stance
    out = {"base": base, "stance": stance, "total": total, "used": used, "left": total - used, "slots": rows}
    if used > total:
        placed = [_Placed(s, p.mod, p.rank, pols.get(s, "")) for p, s in zip(picks, slots, strict=True)]  # type: ignore[arg-type]
        out["forma"] = _forma_hint({p.mod.unique_name: p.mod.polarity for p in picks}, placed, total - used)
    else:
        out["forma"] = []
    return out


def _weapon_state(cat: WeaponCatalog, spec: dict, goal: Goal, owned: dict[str, int] | None) -> _WeaponState:
    gun, enemy, target, stacks = _weapon_gun(cat, spec, goal)
    picks, slots, issues, unused = _weapon_picks(cat, spec, owned)
    mode, chosen_perks = "off", {}
    if cat.incarnon:
        fam, entry, vi = cat.incarnon
        want = spec["incarnon"]["mode"]
        mode = want if want in ("off", "normal", "form") else ("off" if entry["genesis"] else "form")
        if mode == "form" and not inc.can_form(entry):
            mode = "normal"
        if mode != "off":
            tiers = inc.tiers(entry)
            wanted = {int(k): v for k, v in spec["incarnon"]["perks"].items()}
            for t, opts in sorted(tiers.items()):
                pick = next((p for p in opts if p["name"] == wanted.get(t)), None)
                if pick is None:  # the best scored perk with the mods as they are
                    best_s = None
                    for p in opts:
                        if not p["effect"]:
                            continue
                        trial = inc.apply(
                            gun,
                            entry,
                            vi,
                            form=mode == "form",
                            perks=[*chosen_perks.values(), p],
                            stacks=stacks,
                        )
                        r = best_order(trial, totals_for(trial, picks, stacks, enemy), target, enemy)[0]
                        if best_s is None or r.effective_dps > best_s * (1 + 1e-9):
                            pick, best_s = p, r.effective_dps
                if pick:
                    chosen_perks[t] = pick
            gun = inc.apply(
                gun, entry, vi, form=mode == "form", perks=list(chosen_perks.values()), stacks=stacks
            )
    picked = None
    if spec["arcane"]:
        picked = _pick_arcane(gun, cat.arcanes, spec["arcane"], picks, target, stacks, enemy)
        if picked is None:
            issues.append("That arcane doesn't fit this weapon; left out.")
    t = totals_for(gun, picks, stacks, enemy)
    placed = evaluate(gun, t, target, None, enemy)
    if picked and gun.arcane and not _arcane_triggers(picked, placed):
        issues.append(f"{picked.name} needs its element in the build to trigger; not counted.")
        gun.arcane = {}
        t = totals_for(gun, picks, stacks, enemy)
        placed = evaluate(gun, t, target, None, enemy)
    best, order = best_order(gun, t, target, enemy)
    cap = _weapon_capacity(cat, spec, picks, slots)
    if cap["left"] < 0:
        issues.append(
            f"Over capacity by {-cap['left']}: "
            + (
                "polarize "
                + ", ".join(f"{_slot_name(o['slot']).lower()} to {o['name']}" for o in cap["forma"])
                + "."
                if cap["forma"]
                else "even with every slot polarized it doesn't fit; lower ranks or take a mod out."
            )
        )
    return _WeaponState(
        gun,
        enemy,
        target,
        stacks,
        picks,
        slots,
        placed,
        best,
        order,
        issues,
        cap,
        picked,
        chosen_perks,
        mode,
        unused,
    )


def _score_of(r) -> float:
    return float(r.effective_dps or 0.0)


def _judged_against(gun: Gun, enemy) -> str:
    if gun.heavy:
        return "one heavy attack: the hit plus its status damage over time"
    if enemy.level is None:
        return "damage per second against a target without armor or shields"
    pools = [f"{round(enemy.health):,} health"]
    if enemy.shields:
        pools.append(f"{round(enemy.shields):,} shields")
    if enemy.armor:
        pools.append(f"{round(enemy.armor):,} armor" + (", already stripped" if enemy.stripped else ""))
    return f"time to kill a level {enemy.level} {enemy.unit} ({', '.join(pools)})"


def evaluate_weapon(
    cat: WeaponCatalog,
    spec: dict,
    *,
    goal: str = "balanced",
    team: str = "squad",
    owned: dict[str, int] | None = None,
) -> dict:
    spec = clean_spec("weapon", spec)
    g = goal_of(goal)
    st = _weapon_state(cat, spec, g, owned)
    import copy

    bare = copy.deepcopy(st.gun)
    bare.arcane = {}
    unmodded = evaluate(bare, totals_for(bare, [], st.stacks, st.enemy), st.target, None, st.enemy)
    placed, best = st.placed_result, st.best_result
    reorder = None
    if _score_of(best) > _score_of(placed) * 1.0005 and len(st.best_order) > 1:
        t = totals_for(st.gun, st.picks, st.stacks, st.enemy)
        el = [
            p
            for p in st.picks
            if any(
                k in p.effect.stats
                for k in (
                    "heat",
                    "cold",
                    "electricity",
                    "toxin",
                    "blast",
                    "radiation",
                    "gas",
                    "magnetic",
                    "viral",
                    "corrosive",
                )
            )
        ]
        names = [p.mod.name for p in _picks_in_element_order(el, t, st.best_order)]
        combined = sorted(k for k, v in best.by_type.items() if v > 0 and k not in placed.by_type)
        reorder = {
            "order": names,
            "gain": _score_of(best) / max(_score_of(placed), 1e-9) - 1,
            "text": "Elements combine in slot order. Put the elemental mods in this order: "
            + ", ".join(names)
            + (f" (makes {', '.join(combined)})" if combined else "")
            + f": {(_score_of(best) / max(_score_of(placed), 1e-9) - 1) * 100:+.1f}%.",
        }
    cap_rows = {r["slot"]: r for r in st.capacity["slots"]}
    slots = []
    for p, s in zip(st.picks, st.slot_of, strict=True):
        c = cap_rows.get(s, {})
        slots.append(
            {
                "slot": s,
                "id": p.mod.unique_name,
                "name": p.mod.name,
                "rank": p.rank,
                "max_rank": p.mod.max_rank,
                "polarity": p.mod.polarity,
                "drain": c.get("drain"),
                "listed": c.get("listed"),
                "match": c.get("match"),
                "scored": bool(p.effect.stats or p.effect.stacks),
                "why": _why(p)
                or (_text(p.mod.ranks[p.rank] if p.rank < len(p.mod.ranks) else []) + " (not scored)"),
            }
        )
    notes = [
        f"Judged by {_judged_against(st.gun, st.enemy)}; elements combine in the slot order you placed them."
    ]
    if st.riven_unused:
        notes.append("Riven stats not counted: " + ", ".join(st.riven_unused) + ".")
    if st.arcane is not None and not st.gun.arcane:
        notes.append(
            f"{st.arcane.name} is shown but not counted: it depends on things the model doesn't track."
        )
    cond = sorted({c for p in st.picks for c in p.effect.conditional})
    if cond:
        notes.append("Not counted: " + "; ".join(cond[:4]) + ("..." if len(cond) > 4 else ""))
    if st.gun.slot == "MELEE":
        notes.append(
            f"Melee at a {st.gun.combo:g}x combo; damage per second uses the weapon's attack speed, real hits per "
            "second depend on the stance."
        )
    if tau_note(placed):
        notes.append(tau_note(placed))
    return {
        "kind": "weapon",
        "id": cat.gun.unique_name,
        "item": cat.gun.name,
        "slot": cat.gun.slot,
        "goal": g.key,
        "team": team,
        "score": _score_of(placed),
        "stats": placed.as_dict(),
        "best_order_stats": best.as_dict() if reorder else None,
        "unmodded": unmodded.as_dict(),
        "elements": sorted(((k, v) for k, v in placed.by_type.items()), key=lambda kv: -kv[1]),
        "reorder": reorder,
        "capacity": st.capacity,
        "slots": slots,
        "arcane": {"id": st.arcane.unique_name, "name": st.arcane.name, "counted": bool(st.gun.arcane)}
        if st.arcane
        else None,
        "incarnon": {"mode": st.mode, "perks": {str(t): p["name"] for t, p in st.perks.items()}}
        if cat.incarnon
        else None,
        "issues": st.issues,
        "notes": notes,
        "not_judged": [*g.not_judged, ALWAYS_NOT_JUDGED[1]],
    }


def _weapon_changes(a, b) -> list[str]:
    out = []
    for k, label, kind in (
        ("per_shot", "per hit", "n"),
        ("crit_chance", "crit chance", "p"),
        ("crit_multiplier", "crit multiplier", "x"),
        ("status_chance", "status chance", "p"),
        ("multishot", "multishot", "x"),
        ("fire_rate", "fire rate", "x"),
        ("time_to_kill", "time to kill", "s"),
    ):
        x, y = getattr(a, k), getattr(b, k)
        if (
            x is None
            or y is None
            or abs((y or 0) - (x or 0)) < 1e-6
            or (isinstance(x, float) and math.isinf(x))
        ):
            continue
        if kind == "p":
            out.append(f"{label} {_diff_text(x, y)}")
        elif kind == "x":
            out.append(f"{label} {x:.2f} to {y:.2f}")
        elif kind == "s":
            out.append(f"{label} {x:.2f} s to {y:.2f} s")
        else:
            out.append(f"{label} {x:,.0f} to {y:,.0f}")
    return out


def rank_weapon_slot(
    cat: WeaponCatalog,
    spec: dict,
    slot: str,
    *,
    goal: str = "balanced",
    team: str = "squad",
    owned: dict[str, int] | None = None,
    owned_only: bool = False,
    limit: int = 60,
) -> dict:
    spec = clean_spec("weapon", spec)
    g = goal_of(goal)
    if slot != "exilus" and not (slot.isdigit() and 1 <= int(slot) <= SLOTS):
        return {"error": "No such slot."}

    def get(sp: dict) -> dict:
        return sp["exilus"] if slot == "exilus" else sp["slots"][int(slot) - 1]

    cur = get(spec)
    empty = json.loads(json.dumps(spec))
    get(empty).update(id="", rank=0)
    base = _weapon_state(cat, empty, g, owned)
    now = _weapon_state(cat, spec, g, owned) if cur["id"] else base
    s0 = _score_of(base.placed_result) or 1e-9
    others = [p.mod for p in base.picks]
    rows, unscored = [], []
    options = list(cat.mods.values())
    if (
        spec["riven"]["text"].strip()
        and cur["id"] != "riven"
        and not any(s["id"] == "riven" for s in [*spec["slots"], spec["exilus"]])
    ):
        rv = riven_mod(spec["riven"]["text"], cat.gun.slot, spec["riven"]["drain"])
        if rv:
            options.append(rv[0])
    for m in options:
        if (slot == "exilus" and not m.utility) or any(clash(m, o) for o in others):
            continue
        have = _owned_rank(owned, m.unique_name, m.max_rank) if m.unique_name != "riven" else m.max_rank
        if owned_only and owned is not None and have is None:
            continue
        rank = have if owned_only and have is not None else m.max_rank
        e = m.effect(rank)
        if not e.stats and not e.stacks:
            unscored.append(
                {"id": m.unique_name, "name": m.name, "text": _text(m.ranks[-1] if m.ranks else [])}
            )
            continue
        trial = json.loads(json.dumps(spec))
        get(trial).update(id=m.unique_name, rank=rank)
        st = _weapon_state(cat, trial, g, owned)
        gain = _score_of(st.placed_result) / s0 - 1
        changes = _weapon_changes(base.placed_result, st.placed_result)
        effect = _why(Pick(m, rank, e, None))
        rows.append(
            {
                "id": m.unique_name,
                "name": m.name,
                "rank": rank,
                "owned": have,
                "points": gain,
                "vs_current": _score_of(st.placed_result) / (_score_of(now.placed_result) or 1e-9) - 1,
                "fits": st.capacity["left"] >= 0,
                "capacity_left": st.capacity["left"],
                "current": m.unique_name == cur["id"],
                "effect": effect,
                "changes": changes,
                "why": f"{gain * 100:+.1f}% damage for {g.label.lower()}"
                + (": " + ", ".join(changes) if changes else "")
                + ".",
            }
        )
    rows.sort(key=lambda r: (-round(r["points"], 9), not r["fits"], r["name"]))
    return {
        "slot": slot,
        "goal": g.key,
        "current": cur["id"] or None,
        "current_points": _score_of(now.placed_result) / s0 - 1,
        "rows": rows[:limit],
        "more": max(0, len(rows) - limit),
        "unscored": sorted(unscored, key=lambda r: r["name"])[:80],
        "headline": _headline(rows, cur["id"], g.label, "percent"),
        "unit": "percent",
    }


def optimize_weapon(
    cat: WeaponCatalog,
    spec: dict,
    *,
    goal: str = "balanced",
    team: str = "squad",
    owned: dict[str, int] | None = None,
    owned_only: bool = False,
    keep: bool = True,
) -> dict:
    """The most damage for the goal's enemy (builds.search). ``keep``: placed mods stay."""
    spec = clean_spec("weapon", spec)
    g = goal_of(goal)
    if not keep:
        for s in [*spec["slots"], spec["exilus"]]:
            s.update(id="", rank=0)
    st = _weapon_state(cat, spec, g, owned)
    pool = []
    for m in cat.mods.values():
        have = _owned_rank(owned, m.unique_name, m.max_rank)
        rank = have if owned_only and owned is not None else m.max_rank
        if rank is None:
            continue
        e = m.effect(rank)
        if e.stats or e.stacks:
            pool.append(Pick(m, rank, e, None))
    fixed = tuple(st.picks)
    if not spec["arcane"]:  # the best scored arcane, like the suggested build
        best = _pick_arcane(
            st.gun,
            cat.arcanes,
            None,
            list(fixed),
            st.target,
            st.stacks,
            st.enemy,
            owned if owned_only else None,
        )
        if best is not None:
            spec["arcane"] = best.name
            st = _weapon_state(cat, spec, g, owned)
    chosen = search(st.gun, pool, st.target, st.stacks, st.enemy, fixed)
    new = [p for p in chosen if p not in fixed]
    out = json.loads(json.dumps(spec))
    if not out["exilus"]["id"]:  # the cheapest exilus-capable new mod goes there
        ex = min((p for p in new if p.mod.utility), key=lambda p: p.mod.drain(p.rank), default=None)
        if ex is not None:
            out["exilus"].update(id=ex.mod.unique_name, rank=ex.rank)
            new.remove(ex)
    # elemental mods in the order that makes the best combination, after the others
    t = totals_for(st.gun, chosen, st.stacks, st.enemy)
    _, order = best_order(st.gun, t, st.target, st.enemy)
    el_keys = (
        "heat",
        "cold",
        "electricity",
        "toxin",
        "blast",
        "radiation",
        "gas",
        "magnetic",
        "viral",
        "corrosive",
    )
    el_all = [p for p in chosen if any(k in p.effect.stats for k in el_keys)]
    ordered_el = _picks_in_element_order(el_all, t, order)
    new.sort(key=lambda p: (p in el_all, ordered_el.index(p) if p in ordered_el else 0))
    empty = [i for i, s in enumerate(out["slots"]) if not s["id"]]
    for p in new:
        if not empty:
            break
        i = next((i for i in empty if out["slots"][i]["pol"] == p.mod.polarity and p not in el_all), empty[0])
        empty.remove(i)
        out["slots"][i].update(id=p.mod.unique_name, rank=p.rank)
    st = _weapon_state(cat, clean_spec("weapon", out), g, owned)
    forma = _apply_forma(out, st.capacity["forma"])
    return {"spec": out, "eval": evaluate_weapon(cat, out, goal=goal, team=team, owned=owned), "forma": forma}


# -- saved builds ----------------------------------------------------------------------------

PARTS = ("frame", "primary", "secondary", "melee")
PART_KIND = {"frame": "frame", "primary": "weapon", "secondary": "weapon", "melee": "weapon"}
MAX_BUILDS = 300
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def clean_build(raw) -> dict:
    """A saved build (a loadout) with only known keys: name, goal, team, notes and one part per
    slot of the loadout, each an item uniqueName and its build spec."""
    raw = raw if isinstance(raw, dict) else {}
    parts = raw.get("parts") if isinstance(raw.get("parts"), dict) else {}
    out_parts = {}
    for k in PARTS:
        p = parts.get(k)
        if isinstance(p, dict) and p.get("item"):
            out_parts[k] = {
                "item": _str(p.get("item"), 300),
                "item_name": _CTRL.sub("", _str(p.get("item_name"), 80)),
                "spec": clean_spec(PART_KIND[k], p.get("spec")),
            }
    team = str(raw.get("team") or "squad")
    rid = str(raw.get("id") or "")
    return {
        "id": rid if re.fullmatch(r"[0-9a-f]{12}", rid) else "",
        "name": _CTRL.sub("", _str(raw.get("name"), 80)).strip() or "Untitled build",
        "goal": goal_of(raw.get("goal")).key,
        "team": team if team in TEAMS else "squad",
        "notes": _CTRL.sub(" ", _str(raw.get("notes"), 500)),
        "parts": out_parts,
        "created": _str(raw.get("created"), 40),
        "updated": _str(raw.get("updated"), 40),
    }


class BuildStore:
    """Named builds in one JSON file, written crash-safe (fsutil.atomic_write_text)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.lock = threading.Lock()

    def all(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = data.get("builds") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return []
        out = [clean_build(b) for b in rows if isinstance(b, dict)]
        return [b for b in out if b["id"]]

    def _write(self, rows: list[dict]) -> None:
        from ..fsutil import atomic_write_text

        atomic_write_text(self.path, json.dumps({"version": 1, "builds": rows}, indent=1))

    def save(self, raw) -> dict:
        b = clean_build(raw)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with self.lock:
            rows = self.all()
            old = next((r for r in rows if r["id"] == b["id"]), None) if b["id"] else None
            if old is None:
                if len(rows) >= MAX_BUILDS:
                    raise ValueError(f"You have {MAX_BUILDS} saved builds; delete some first.")
                b["id"] = secrets.token_hex(6)
                b["created"] = now
                rows.append(b)
            else:
                b["created"] = old["created"] or now
                rows[rows.index(old)] = b
            b["updated"] = now
            self._write(rows)
        return b

    def duplicate(self, bid: str) -> dict:
        src = next((r for r in self.all() if r["id"] == bid), None)
        if src is None:
            raise KeyError("That build isn't saved any more.")
        copy_ = dict(src, id="", name=(src["name"] + " (copy)")[:80])
        return self.save(copy_)

    def delete(self, bid: str) -> bool:
        with self.lock:
            rows = self.all()
            keep = [r for r in rows if r["id"] != bid]
            if len(keep) == len(rows):
                return False
            self._write(keep)
        return True


# -- sharing as text -------------------------------------------------------------------------

CODE_PREFIX = "OWF1:"
MAX_CODE = 24000


def encode_build(b: dict) -> str:
    data = {k: b[k] for k in ("name", "goal", "team", "notes", "parts")}
    raw = zlib.compress(json.dumps(data, separators=(",", ":")).encode("utf-8"), 9)
    return CODE_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_build(text: str) -> dict:
    """The build from shared text: the line starting with OWF1:. Raises ValueError."""
    m = re.search(re.escape(CODE_PREFIX) + r"([A-Za-z0-9_-]+)", str(text or "")[:200000])
    if not m:
        raise ValueError(
            "No build code found. Paste the whole text, including the line that starts with OWF1:."
        )
    code = m.group(1)
    if len(code) > MAX_CODE:
        raise ValueError("That build code is too long.")
    try:
        raw = base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))
        d = zlib.decompressobj()
        data = json.loads(d.decompress(raw, 200000).decode("utf-8"))
    except (ValueError, zlib.error, UnicodeDecodeError) as exc:
        raise ValueError("That build code is damaged; copy it again.") from exc
    b = clean_build(data)
    b["id"] = ""
    return b


def export_text(b: dict, names: dict[str, str], evals: dict[str, dict] | None = None) -> str:
    """A build as plain text to share: readable lines, then the code the app imports."""
    g = goal_of(b["goal"])
    lines = [f"OpenWarframe build: {b['name']}", f"Goal: {g.label} ({TEAM_LABELS.get(b['team'], b['team'])})"]
    if b.get("notes"):
        lines.append(f"Notes: {b['notes']}")

    def mod_line(label: str, s: dict) -> str | None:
        if not s or not s.get("id"):
            return None
        name = "Riven Mod" if s["id"] == "riven" else names.get(s["id"], s["id"].rsplit("/", 1)[-1])
        pol = f", {POLARITIES[s['pol']]} slot" if s.get("pol") else ""
        rank = "" if s["id"] == "riven" else f" rank {s['rank']}"
        return f"  {label}: {name}{rank}{pol}"

    titles = {"frame": "Warframe", "primary": "Primary", "secondary": "Secondary", "melee": "Melee"}
    for part in PARTS:
        p = b["parts"].get(part)
        if not p:
            continue
        sp = p["spec"]
        lines.append("")
        lines.append(f"{titles[part]}: {p['item_name'] or names.get(p['item'], p['item'])}")
        if part == "frame":
            x = mod_line("Aura", sp.get("aura"))
            if x:
                lines.append(x)
        for i, s in enumerate(sp["slots"]):
            x = mod_line(str(i + 1), s)
            if x:
                lines.append(x)
        x = mod_line("Exilus", sp.get("exilus"))
        if x:
            lines.append(x)
        if part == "frame":
            arcs = [f"{names.get(a['id'], a['id'])} rank {a['rank']}" for a in sp["arcanes"] if a["id"]]
            if arcs:
                lines.append("  Arcanes: " + ", ".join(arcs))
            sh = [s for s in sp["shards"] if s]
            if sh:
                lines.append(
                    f"  Archon Shards{' (Tauforged)' if sp['tauforged'] else ''}: "
                    + ", ".join(f"{fr.SHARD_STATS[s][0]} {STAT_LABEL.get(s, s)}" for s in sh)
                )
        else:
            if sp.get("arcane"):
                lines.append(f"  Arcane: {sp['arcane']}")
            if sp["riven"]["text"].strip() and any(s["id"] == "riven" for s in [*sp["slots"], sp["exilus"]]):
                lines.append(
                    "  Riven: " + "; ".join(x.strip() for x in sp["riven"]["text"].splitlines() if x.strip())
                )
        e = (evals or {}).get(part)
        if e and not e.get("error"):
            s = e["stats"]
            if e["kind"] == "frame":
                lines.append(
                    f"  Strength {round(s['strength'] * 100)}%, Duration {round(s['duration'] * 100)}%, Range "
                    f"{round(s['range'] * 100)}%, Efficiency {round(s['efficiency'] * 100)}%, effective health "
                    f"{s['effective_health']:,.0f}; {e['score']:.1f} points for {g.label.lower()}"
                )
            else:
                lines.append(
                    f"  {s['total_dps']:,.0f} damage per second to health, crit {round(s['crit_chance'] * 100)}%, status {round(s['status_chance'] * 100)}%"
                )
    lines += ["", "Import in OpenWarframe (Build workbench, Import):", encode_build(b)]
    return "\n".join(lines)


def names_for(conn: sqlite3.Connection, b: dict) -> dict[str, str]:
    ids = set()
    for p in b["parts"].values():
        ids.add(p["item"])
        sp = p["spec"]
        for s in [*sp["slots"], sp.get("exilus") or {}, sp.get("aura") or {}, *sp.get("arcanes", [])]:
            if s.get("id"):
                ids.add(s["id"])
    out: dict[str, str] = {}
    ids_l = sorted(ids)
    for i in range(0, len(ids_l), 500):
        chunk = ids_l[i : i + 500]
        q = f"SELECT unique_name, name FROM item WHERE unique_name IN ({','.join('?' * len(chunk))})"  # noqa: S608
        out.update(dict(conn.execute(q, chunk).fetchall()))
    return out
