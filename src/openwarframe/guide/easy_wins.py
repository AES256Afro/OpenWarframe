"""Easy wins: things an account can do now for little effort, read from the profile and
the inventory. Each check returns at most one card; the page lists them quickest first.

Mastery numbers reuse the mastery planner's math (intrinsics, star chart, leveling), so
both pages agree.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import yaml

from ..codex import Codex
from ..inventory import Inventory
from ..report.model import Report
from .mastery import INTRINSIC_MASTERY, intrinsic_units, item_value, partial_units, starchart_units, tau_units
from .tau import TAU_QUEST, quest_done

# The quick ones first: a menu action, then a short mission, then longer work.
EFFORT_ORDER = {"now": 0, "short": 1, "longer": 2}

CATALYST = "/Lotus/Types/Items/MiscItems/OrokinCatalyst"
REACTOR = "/Lotus/Types/Items/MiscItems/OrokinReactor"
INSTALLABLE = {  # uniqueName -> what it goes on
    CATALYST: "a weapon or companion without one",
    REACTOR: "a Warframe without one",
    "/Lotus/Types/Items/MiscItems/UtilityUnlocker": "a Warframe's Exilus slot",
    "/Lotus/Types/Items/MiscItems/WeaponUtilityUnlocker": "a weapon's Exilus slot",
    "/Lotus/Types/Items/MiscItems/WeaponPrimaryArcaneUnlocker": "a primary weapon's arcane slot",
    "/Lotus/Types/Items/MiscItems/WeaponSecondaryArcaneUnlocker": "a secondary weapon's arcane slot",
    "/Lotus/Types/Items/MiscItems/WeaponMeleeArcaneUnlocker": "a melee weapon's arcane slot",
    "/Lotus/Types/Items/MiscItems/WeaponAmpArcaneUnlocker": "an Amp's arcane slot",
    "/Lotus/Types/Items/MiscItems/WeaponArchGunArcaneUnlocker": "an Archgun's arcane slot",
}
SHARD_PREFIX = "/Lotus/Types/Gameplay/NarmerSorties/ArchonCrystal"
GENESIS_MARK = "/IncarnonAdapters/"
LENS_PREFIX = "/Lotus/Upgrades/Focus/"
VEILED_RIVEN = "/Lotus/Upgrades/Mods/Randomized/Raw"
RIVEN_CIPHER = "/Lotus/Types/Items/MiscItems/RivenIdentifier"
# Nightwave seasons keep their own standing that never needs a rank-up sacrifice
NIGHTWAVE_PREFIX = "RadioLegion"
SMALLEST_RANK_CAP = 5000  # rank 0 of the usual syndicate ladder holds 5,000
# What a Founder pack of each tier gave that can't be had any other way (by name). The
# Master pack had Excalibur Prime and Skana Prime; Grand Master added Lato Prime.
FOUNDER_TIERS = {1: "Disciple", 2: "Hunter", 3: "Master", 4: "Grand Master"}
FOUNDER_ITEMS = {3: ["Excalibur Prime", "Skana Prime"], 4: ["Excalibur Prime", "Skana Prime", "Lato Prime"]}
FOCUS_SCHOOLS = {
    "AP_ATTACK": "Madurai",
    "AP_DEFENSE": "Vazarin",
    "AP_TACTIC": "Naramon",
    "AP_POWER": "Zenurik",
    "AP_WARD": "Unairu",
}
FOCUS_WORTH_SPENDING = 100_000


def load_account_kb(kb_root: Path | None) -> dict:
    """kb/account/*.yaml merged: quests.yaml (quest rewards) and wins.yaml (currency tips)."""
    out: dict = {}
    if not kb_root:
        return out
    for name in ("quests", "wins"):
        path = kb_root / "account" / f"{name}.yaml"
        if path.exists():
            out[name] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return out


def _win(id_: str, group: str, title: str, detail: str, effort: str, **extra) -> dict:
    return {
        "id": id_,
        "group": group,
        "title": title,
        "detail": detail,
        "effort": effort,
        "items": [],
        **extra,
    }


def _mp(n: int) -> str:
    return f"{n:,} MP"


# -- profile checks ------------------------------------------------------------------


def intrinsics_win(report: Report) -> dict | None:
    now = [u for u in intrinsic_units(report) if u.route == "intrinsics"]
    if not now:
        return None
    w = _win(
        "intrinsics",
        "Mastery",
        f"Spend banked intrinsic points: {len(now)} rank{'s' if len(now) != 1 else ''}",
        f"The points you already hold pay for these. Each intrinsic rank is {_mp(INTRINSIC_MASTERY)}.",
        "now",
        mastery=len(now) * INTRINSIC_MASTERY,
    )
    w["items"] = [{"name": u.label, "note": u.detail} for u in now]
    return w


def starchart_wins(report: Report, tau_done: bool | None, steel_path_open: bool) -> list[dict]:
    out: list[dict] = []
    units = starchart_units(report)
    nodes = [u for u in units if u.label.endswith("star chart nodes")]
    junctions = [u for u in units if u.label == "Junction"]
    if junctions:
        out.append(
            _win(
                "junctions",
                "Mastery",
                f"{len(junctions)} junction{'s' if len(junctions) != 1 else ''} not cleared",
                "Each junction is 1,000 MP the first time.",
                "short",
                mastery=sum(u.mastery for u in junctions),
            )
        )
    if nodes:
        n = sum(int(u.label.split()[0]) for u in nodes)
        out.append(
            _win(
                "starchart",
                "Mastery",
                f"{n} star chart node{'s' if n != 1 else ''} not cleared",
                "Clearing a node for the first time gives its mastery once.",
                "longer",
                mastery=sum(u.mastery for u in nodes),
            )
        )
    tau_left = tau_units(report, "starchart")
    if tau_done and tau_left:
        w = _win(
            "tau_nodes",
            "Mastery",
            f"{len(tau_left)} Tau node{'s' if len(tau_left) != 1 else ''} not cleared",
            "Each Fornax and Perita node is 1,000 MP the first time, more than any Origin node.",
            "short",
            mastery=sum(u.mastery for u in tau_left),
        )
        w["items"] = [{"name": u.label} for u in tau_left]
        out.append(w)
    if steel_path_open:
        sp_left = tau_units(report, "steel_path")
        if tau_done and sp_left:
            w = _win(
                "tau_steel_path",
                "Mastery",
                f"{len(sp_left)} Tau node{'s' if len(sp_left) != 1 else ''} not cleared on the Steel Path",
                "1,000 MP each again on the Steel Path. The Hokra Brothers hunt you there and drop arcanes.",
                "longer",
                mastery=sum(u.mastery for u in sp_left),
            )
            w["items"] = [{"name": u.label} for u in sp_left]
            out.append(w)
    return out


def leveling_win(report: Report) -> dict | None:
    """Owned items below rank 30: the cheapest mastery there is, they only need affinity."""
    units = [u for u in partial_units(report) if u.route == "partial"]
    if not units:
        return None
    w = _win(
        "leveling",
        "Mastery",
        f"Finish leveling {len(units)} item{'s' if len(units) != 1 else ''} you already have",
        "Leveled partway: each needs affinity only. Closest to rank 30 first.",
        "longer",
        mastery=sum(u.mastery for u in units),
    )
    w["items"] = [{"name": u.label, "note": _mp(u.mastery) + " left"} for u in units[:12]]
    return w


def syndicate_capped_win(report: Report, codex: Codex) -> dict | None:
    """Syndicates sitting at the most standing their rank can hold: standing earned for
    them is thrown away until you rank up."""
    rows = []
    for s in report.syndicates:
        if s.tag.startswith(NIGHTWAVE_PREFIX) or s.rank < 0:
            continue
        row = codex.conn.execute("SELECT data FROM syndicate WHERE tag = ?", (s.tag,)).fetchone()
        try:
            titles = json.loads(row[0]).get("titles") or [] if row else []
        except (ValueError, TypeError):
            continue
        by_level = {t.get("level"): t for t in titles if isinstance(t, dict)}
        cur, nxt = by_level.get(s.rank), by_level.get(s.rank + 1)
        top = (cur or {}).get("maxStanding")
        # Kahl's Garrison and the like count a few points per rank and rank up on their own
        if cur and nxt and isinstance(top, int) and top >= SMALLEST_RANK_CAP and s.standing >= top:
            rows.append({"name": s.name, "note": f"rank {s.rank}, standing full"})
    if not rows:
        return None
    w = _win(
        "syndicate_capped",
        "Syndicates",
        f"Rank up {len(rows)} syndicate{'s' if len(rows) != 1 else ''} at full standing",
        "Their standing is full for the rank you hold, so anything you earn for them now is lost. "
        "Rank up at the syndicate (it asks for a sacrifice) to start counting again.",
        "short",
    )
    w["items"] = rows
    return w


def tau_wins(tau: dict | None) -> list[dict]:
    """From the Tau planner: the turn-ins and rank-ups that fit today."""
    out: list[dict] = []
    if not tau or not tau.get("available"):
        return out
    if tau.get("quest_done") is False:
        out.append(
            _win(
                "tau_quest",
                "Quests",
                "Play the Tau quest",
                "It gives the Brysko blueprint and opens Fornax and Perita: 12 nodes at 1,000 MP each, "
                "two syndicates and the new loot on the Tau page.",
                "longer",
                link="tau",
            )
        )
        return out
    for s in tau.get("syndicates", []):
        steps = (s.get("plan") or {}).get("steps") or []
        turned = sum(st["standing"] for st in steps if st["kind"] == "turn_in")
        up = next((st for st in steps if st["kind"] == "rank_up"), None)
        if not steps:
            continue
        if turned and up:
            title = f"Turn in {turned:,} {s['name']} standing and rank up to {up['title']}"
        elif up:
            title = f"Rank up {s['name']} to {up['title']}"
        else:
            title = f"Turn in {turned:,} {s['name']} standing"
        w = _win(
            f"tau_turnin_{s['tag']}",
            "Syndicates",
            title,
            "Only what fits before the rank's standing cap and today's limit, in this order; the "
            "cards and specimens later rank-ups ask for are kept.",
            "now",
            link="tau",
        )
        for st in steps:
            if st["kind"] == "rank_up":
                w["items"].append(
                    {"name": f"Rank up to {st['title']}", "note": "you hold the sacrifice and credits"}
                )
            else:
                w["items"] += [
                    {"name": f"Turn in {x['count']} x {x['name']}", "note": f"{x['standing']:,}"}
                    for x in st["items"]
                ]
        keep = [k for k in (s.get("plan") or {}).get("keep", []) if k.get("held")]
        if keep:
            w["items"].append(
                {
                    "name": "Keep " + ", ".join(f"{min(k['held'], k['need'])} x {k['name']}" for k in keep),
                    "note": "later rank-ups ask for them",
                }
            )
        out.append(w)
    return out


# -- inventory checks ----------------------------------------------------------------


def _quests_done(inventory: Inventory, codex: Codex, tau_done: bool | None) -> dict[str, bool]:
    """uniqueName -> completed, from the inventory. An inventory file read before Tau can't
    show the Tau quest, but the profile can (guide.tau.quest_done); that wins."""
    quests = dict(inventory.quests or {})
    if tau_done:
        quests[TAU_QUEST] = True
    return quests


def quest_wins(inventory: Inventory, codex: Codex, kb: dict, tau_done: bool | None = None) -> list[dict]:
    if inventory.quests is None:
        return []
    progress = _quests_done(inventory, codex, tau_done)
    info = (kb.get("quests") or {}).get("quests") or {}
    skip = set((kb.get("quests") or {}).get("not_quests") or [])
    keys = {
        uid: name
        for uid, name in codex.conn.execute("SELECT unique_name, name FROM item WHERE category = 'Quest'")
        if name not in skip
    }

    def row(name: str) -> dict:
        q = info.get(name) or {}
        note = "; ".join(
            x for x in (q.get("reward"), f"opens {q['unlocks']}" if q.get("unlocks") else None) if x
        )
        return {"name": name, "note": note or None, "starts": q.get("starts")}

    started = sorted(keys[u] for u, done in progress.items() if u in keys and not done)
    unstarted = sorted(name for u, name in keys.items() if u not in progress)
    out: list[dict] = []
    if started:
        w = _win(
            "quests_started",
            "Quests",
            f"Finish {len(started)} quest{'s' if len(started) != 1 else ''} you started",
            "Quest rewards are often a Warframe blueprint, and later content waits on some of them.",
            "longer",
        )
        w["items"] = [row(n) for n in started]
        out.append(w)
    if unstarted:
        w = _win(
            "quests_new",
            "Quests",
            f"{len(unstarted)} quest{'s' if len(unstarted) != 1 else ''} not started",
            "Quests your account has no key for yet. Some need an earlier quest first.",
            "longer",
        )
        w["items"] = [row(n) for n in unstarted]
        out.append(w)
    return out


def foundry_win(inventory: Inventory, codex: Codex, now: datetime) -> dict | None:
    ready = []
    for p in inventory.pending:
        at = p.get("ready_at")
        try:
            when = datetime.fromisoformat(at) if at else None
        except ValueError:
            when = None
        if when and when <= now:
            ready.append(codex.display_name(p["recipe"]))
    if not ready:
        return None
    w = _win(
        "foundry",
        "Inventory",
        f"Claim {len(ready)} finished item{'s' if len(ready) != 1 else ''} in the Foundry",
        "Done building as of now, going by the build times in your inventory file.",
        "now",
    )
    w["items"] = [{"name": n} for n in sorted(ready)]
    return w


def blueprints_win(blueprints: list[dict] | None) -> dict | None:
    ready = [b for b in blueprints or [] if b.get("ready") and b.get("mastered") is False]
    if not ready:
        return None
    w = _win(
        "blueprints_ready",
        "Inventory",
        f"Build {len(ready)} blueprint{'s' if len(ready) != 1 else ''} you can already afford",
        "You hold every part for these, and they make something you have not mastered.",
        "now",
        link="blueprints",
    )
    w["items"] = [{"name": b["name"]} for b in ready[:15]]
    return w


def install_win(inventory: Inventory, codex: Codex) -> dict | None:
    rows = []
    for uid, where in INSTALLABLE.items():
        n = inventory.misc.get(uid, 0)
        if n:
            rows.append({"name": codex.name_of(uid), "note": f"{n} x, for {where}"})
    lenses = sum(n for uid, n in inventory.misc.items() if uid.startswith(LENS_PREFIX) and "Lens" in uid)
    if lenses:
        rows.append({"name": "Focus Lenses", "note": f"{lenses} x, install on gear you level"})
    if not rows:
        return None
    w = _win(
        "install",
        "Inventory",
        "Upgrades sitting in your inventory",
        "Each of these does nothing until it is installed.",
        "now",
    )
    w["items"] = rows
    return w


def incarnon_win(inventory: Inventory, codex: Codex) -> dict | None:
    rows = []
    owned_names = {}
    for uid in inventory.equipment:
        owned_names.setdefault(codex.name_of(uid), []).append(uid)
    for uid, n in inventory.misc.items():
        if GENESIS_MARK not in uid or not n:
            continue
        name = codex.name_of(uid)
        weapon = name.removesuffix(" Incarnon Genesis")
        have = owned_names.get(weapon) or []
        if not have:
            note = f"you don't own {weapon}"
        elif any(w in inventory.evolutions for w in have):
            note = "already installed on your copy; this one is spare"
        else:
            note = "install it at Cavalero in the Chrysalith (Zariman)"
        rows.append({"name": name, "note": f"{n} x, {note}", "ready": bool(have)})
    if not rows:
        return None
    rows.sort(key=lambda r: (not r.pop("ready"), r["name"]))
    w = _win(
        "incarnon",
        "Inventory",
        f"{len(rows)} Incarnon Genesis adapter{'s' if len(rows) != 1 else ''} not in use",
        "An adapter turns its weapon into an Incarnon weapon once installed.",
        "now",
    )
    w["items"] = rows
    return w


def shards_win(inventory: Inventory, codex: Codex) -> dict | None:
    held = {uid: n for uid, n in inventory.misc.items() if uid.startswith(SHARD_PREFIX) and n}
    if not held:
        return None
    rows = [{"name": codex.name_of(uid), "note": f"{n} x"} for uid, n in sorted(held.items())]
    fuse = [
        codex.name_of(uid)
        for uid, n in held.items()
        if n >= 3 and not uid.endswith("Mythic") and uid != SHARD_PREFIX
    ]
    detail = (
        "Loose shards give nothing until they are socketed into a Warframe at the Helminth chair "
        "(the Archon Shard segment comes from the Veilbreaker quest)."
    )
    if fuse:
        detail += (
            " With the Helminth Coalescent Segment (Bird 3, Cavia rank 2), three of one color fuse "
            f"into a Tauforged one: {', '.join(sorted(fuse))}."
        )
    w = _win(
        "archon_shards",
        "Inventory",
        f"{sum(held.values())} Archon Shard{'s' if sum(held.values()) != 1 else ''} not socketed",
        detail,
        "now",
    )
    w["items"] = rows
    return w


def riven_win(inventory: Inventory, codex: Codex) -> dict | None:
    veiled = {uid: m["unranked"] for uid, m in inventory.mods.items() if uid.startswith(VEILED_RIVEN)}
    n = sum(veiled.values())
    if not n:
        return None
    ciphers = inventory.misc.get(RIVEN_CIPHER, 0)
    detail = "A veiled riven shows its stats once you finish its challenge."
    if ciphers:
        detail += f" You hold {ciphers} Veiled Riven Cipher{'s' if ciphers != 1 else ''}, which complete a challenge for you."
    w = _win("rivens", "Inventory", f"Unveil {n} riven mod{'s' if n != 1 else ''}", detail, "short")
    w["items"] = [{"name": codex.name_of(uid), "note": f"{c} x"} for uid, c in sorted(veiled.items())]
    return w


def unleveled_win(report: Report) -> dict | None:
    """In the inventory but never leveled: mastery for the price of leveling only."""
    rows = [m for m in report.missing if m.owned]
    if not rows:
        return None
    total = sum(item_value(m.name, m.category) for m in rows)
    w = _win(
        "owned_unleveled",
        "Mastery",
        f"Level {len(rows)} item{'s' if len(rows) != 1 else ''} you own but never used",
        "Already built and in your Arsenal; they count once leveled.",
        "longer",
        mastery=total,
    )
    w["items"] = [{"name": m.name, "note": m.category} for m in rows[:15]]
    return w


def founder_win(report: Report, inventory: Inventory) -> dict | None:
    tier = inventory.founder
    names = FOUNDER_ITEMS.get(tier or 0)
    if not names:
        return None
    mastered = {o.name for o in report.owned if o.mastered}
    owned = {o.name for o in report.owned}
    rows = []
    for name in names:
        if name in mastered:
            state = "mastered"
        elif name in owned:
            state = "leveled partway"
        else:
            state = "not leveled"
        rows.append({"name": name, "note": state})
    left = [r for r in rows if r["note"] != "mastered"]
    title = (
        f"{FOUNDER_TIERS.get(tier, 'Founder')} Founder: every exclusive mastered"
        if not left
        else f"{FOUNDER_TIERS.get(tier, 'Founder')} Founder: {len(left)} exclusive{'s' if len(left) != 1 else ''} to level"
    )
    w = _win(
        "founder",
        "Account",
        title,
        "Items only Founder packs gave. Nobody can get them now, so keep them.",
        "now" if not left else "longer",
    )
    w["items"] = rows
    w["done"] = not left
    return w


def focus_win(inventory: Inventory) -> dict | None:
    pools = {FOCUS_SCHOOLS.get(k, k): n for k, n in inventory.focus.items() if n}
    total = sum(pools.values())
    if total < FOCUS_WORTH_SPENDING:
        return None
    w = _win(
        "focus",
        "Account",
        f"{total:,} Focus banked",
        "The Old Peace (Update 41) added five nodes to every school. Unbinding a Way-Bound node "
        "costs 750,000 Focus and a Brilliant Eidolon Shard and makes it work in every school. "
        "Spent Focus can't be refunded, so pick nodes first.",
        "now",
    )
    w["items"] = [{"name": k, "note": f"{n:,}"} for k, n in sorted(pools.items(), key=lambda kv: -kv[1])]
    return w


def helminth_win(inventory: Inventory) -> dict | None:
    if inventory.helminth_fed is not None:
        return None
    return _win(
        "helminth",
        "Account",
        "Get the Helminth",
        "It lets every Warframe take a subsumed ability, socket Archon Shards and take weekly "
        "Invigorations. The segment blueprint is 15,000 Entrati standing from Son in the "
        "Necralisk (MR 8, Entrati rank 3).",
        "longer",
    )


def weekly_win(inventory: Inventory, codex: Codex, kb: dict, tau_done: bool | None = None) -> dict | None:
    tips = (kb.get("wins") or {}).get("weekly") or []
    if not tips:
        return None
    progress = _quests_done(inventory, codex, tau_done)
    done = {
        name
        for uid, name in codex.conn.execute("SELECT unique_name, name FROM item WHERE category = 'Quest'")
        if progress.get(uid)
    }
    rows = []
    for t in tips:
        if t.get("helminth") and inventory.helminth_fed is None:
            note = "needs the Helminth"
        elif t.get("needs") and inventory.quests is not None and t["needs"] not in done:
            note = f"needs the {t['needs']} quest"
        else:
            note = None
        rows.append({"name": t["name"], "note": note, "text": t.get("text"), "open": note is None})
    rows.sort(key=lambda r: not r["open"])
    w = _win(
        "weekly",
        "Weekly",
        f"Weekly rewards: {sum(r['open'] for r in rows)} open to you",
        "These reset on Monday 00:00 UTC and don't carry over, so a missed week is gone.",
        "short",
    )
    w["items"] = rows
    return w


def currency_wins(inventory: Inventory, codex: Codex, kb: dict) -> list[dict]:
    """Stockpiled currencies with a vendor that takes them (kb/account/wins.yaml)."""
    out: list[dict] = []
    for tip in (kb.get("wins") or {}).get("currencies") or []:
        uid = tip.get("item")
        n = inventory.misc.get(uid, 0) if uid else 0
        if uid == "RegalAya":
            n = inventory.regal_aya or 0
        if n < int(tip.get("min") or 1):
            continue
        name = codex.name_of(uid) if uid and uid.startswith("/") else tip.get("name", uid)
        out.append(
            _win(
                f"currency_{name}",
                "Currencies",
                f"Spend {n:,} {name}",
                tip.get("text", ""),
                tip.get("effort", "now"),
                source=tip.get("source"),
            )
        )
    return out


def build_wins(
    report: Report,
    codex: Codex,
    inventory: Inventory | None,
    kb_root: Path | None = None,
    *,
    tau: dict | None = None,
    blueprints: list[dict] | None = None,
    steel_path_open: bool = False,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(UTC)
    kb = load_account_kb(kb_root)
    wins: list[dict | None] = [intrinsics_win(report), syndicate_capped_win(report, codex)]
    wins += tau_wins(tau)
    tau_done = quest_done(report, inventory)
    wins += starchart_wins(report, tau_done, steel_path_open)
    wins.append(leveling_win(report))
    if inventory is not None:
        wins += [
            foundry_win(inventory, codex, now),
            blueprints_win(blueprints),
            install_win(inventory, codex),
            incarnon_win(inventory, codex),
            shards_win(inventory, codex),
            riven_win(inventory, codex),
            unleveled_win(report),
            founder_win(report, inventory),
            focus_win(inventory),
            helminth_win(inventory),
            weekly_win(inventory, codex, kb, tau_done),
        ]
        wins += quest_wins(inventory, codex, kb, tau_done)
        wins += currency_wins(inventory, codex, kb)
    out = [w for w in wins if w]
    out.sort(key=lambda w: (w.get("done", False), EFFORT_ORDER.get(w["effort"], 3)))
    return {
        "available": True,
        "has_inventory": inventory is not None,
        "inventory_date": inventory.loaded_at.isoformat() if inventory is not None else None,
        "wins": out,
        "last_verified": str(((kb.get("wins") or {}).get("last_verified")) or ""),
        "sources": ((kb.get("quests") or {}).get("sources") or [])
        + ((kb.get("wins") or {}).get("sources") or []),
    }
