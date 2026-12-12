"""Build a Report from a snapshot and the codex."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from urllib.parse import quote

from ..account.model import SUIT_CATEGORIES, Snapshot
from ..account.summary import MASTERY_CATEGORIES
from ..codex.queries import Codex
from ..inventory import Inventory
from .model import (
    AchievementRow,
    CategoryRow,
    ComponentRow,
    Headline,
    Identity,
    IntrinsicRow,
    MasteryEstimate,
    MissingItem,
    NodeRow,
    OwnedItem,
    Report,
    SourceRow,
    SourceStamp,
    SyndicateRow,
    UsageRow,
    ways_label,
)

INTRINSIC_NAMES = {
    "LPS_TACTICAL": "Railjack: Tactical",
    "LPS_PILOTING": "Railjack: Piloting",
    "LPS_GUNNERY": "Railjack: Gunnery",
    "LPS_ENGINEERING": "Railjack: Engineering",
    "LPS_COMMAND": "Railjack: Command",
    "LPS_DRIFT_RIDING": "Drifter: Riding",
    "LPS_DRIFT_COMBAT": "Drifter: Combat",
    "LPS_DRIFT_OPPORTUNITY": "Drifter: Opportunity",
    "LPS_DRIFT_ENDURANCE": "Drifter: Endurance",
    "LPP_SPACE": "Railjack intrinsic points (unspent pool)",
    "LPP_DRIFTER": "Drifter intrinsic points (unspent pool)",
}
INTRINSIC_MASTERY_PER_RANK = 1500
INTRINSIC_POINT = 1000  # the profile stores point pools in thousandths of a point
# Star chart mastery: 241 nodes award mastery, 14,569 in total (about 60 each); Steel
# Path awards the same again. Junctions are 1,000 each, normal and Steel Path.
STARCHART_MASTERY_NODES = 241
STARCHART_MASTERY_TOTAL = 14_569
JUNCTION_MASTERY = 1000
# Tau system (Update 45): each Fornax and Perita node gives 1,000 the first time and 1,000
# more on the Steel Path (patch notes 45.0; wiki Fornax and Perita node tables, 2026-12-12).
# They are counted apart from the Origin average above.
TAU_NODE_MASTERY = 1000
TAU_NODE_PREFIX = "TauNode"
WIKI = "https://wiki.warframe.com/w/"
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


LEGENDARY_BASE = 2_250_000  # mastery for rank 30
LEGENDARY_STEP = 147_500  # each Legendary rank above 30 costs the same


def rank_threshold(rank: int) -> int:
    """Total mastery a rank needs: 2,500 x rank² up to 30, then 147,500 per Legendary rank."""
    if rank <= 30:
        return 2500 * rank * rank
    return LEGENDARY_BASE + LEGENDARY_STEP * (rank - 30)


def starchart_mastery(nodes_done: int) -> int:
    """Estimated mastery for ``nodes_done`` completed star chart nodes."""
    done = min(max(nodes_done, 0), STARCHART_MASTERY_NODES)
    return round(done * STARCHART_MASTERY_TOTAL / STARCHART_MASTERY_NODES)


def xp_for_rank(rank: int, suit: bool) -> int:
    return (1000 if suit else 500) * rank * rank


def wiki_url(name: str) -> str:
    return WIKI + quote(name.replace(" ", "_"))


def _pretty(key: str) -> str:
    return _CAMEL.sub(" ", key).replace("_", " ").strip()


_RADIO = re.compile(r"^RadioLegion(Intermission)?(\d*)Syndicate$")


def syndicate_label(name: str, tag: str, ambiguous: bool) -> str:
    """Disambiguate syndicates that share a display name (every Nightwave season is
    called "Nightwave")."""
    m = _RADIO.match(tag)
    if m:
        kind = "Intermission" if m.group(1) else "Series"
        return f"Nightwave {kind} {m.group(2) or 1}"
    if ambiguous:
        return f"{name} ({tag.removesuffix('Syndicate')})"
    return name


def _eligible_items(codex: Codex) -> list[tuple[str, str, str, int, bool]]:
    """(uniqueName, name, category, mastery_req, hidden) for mastery-eligible items.

    Eligible: a masterable category and not flagged ``excludeFromCodex`` (modular
    parts, enemy variants). Hidden items are kept so owned ones still count.
    """
    placeholders = ",".join("?" * len(MASTERY_CATEGORIES))
    out = []
    for uid, name, cat, mr, data in codex.conn.execute(
        f"SELECT unique_name, name, category, mastery_req, data FROM item WHERE category IN ({placeholders})",
        MASTERY_CATEGORIES,
    ):
        hidden = bool(json.loads(data or "{}").get("excludeFromCodex"))
        out.append((uid, name, cat, int(mr or 0), hidden))
    return out


def _syndicate_max_ranks(codex: Codex) -> dict[str, int]:
    """Highest rank per syndicate tag, from the rank titles in the codex.

    Nightwave seasons list prestige ranks into the hundreds; the season itself is 30 ranks,
    which is what "maxed" means there.
    """
    out: dict[str, int] = {}
    for tag, data in codex.conn.execute("SELECT tag, data FROM syndicate"):
        try:
            levels = [int(t["level"]) for t in json.loads(data or "{}").get("titles") or [] if "level" in t]
        except (ValueError, TypeError, KeyError):
            continue
        if levels:
            out[tag] = 30 if tag.startswith("RadioLegion") else max(levels)
    return out


def _farmable_relics(codex: Codex) -> set[str]:
    from ..codex.queries import farmable_relics

    return farmable_relics(codex.conn)


def _source_rows(codex: Codex, unique_name: str, farmable: set[str], limit: int = 6) -> list[SourceRow]:
    rows: list[SourceRow] = []
    for s in codex.sources_for(unique_name):
        if s.kind == "market":
            continue
        is_farm = None
        if s.kind == "relic":
            is_farm = s.extra.get("relic") in farmable
        rows.append(SourceRow(kind=s.kind, where=s.where, detail=s.detail, farmable=is_farm))
    # farmable relics and non-relic sources first, then vaulted relics
    rows.sort(
        key=lambda r: (r.kind == "relic" and not r.farmable, r.kind != "vendor" and r.kind != "syndicate")
    )
    return rows[:limit]


def _ways(bp: list[SourceRow], comps: list[ComponentRow], tradeable: bool, has_recipe: bool) -> list[str]:
    """How an item can be obtained, as codes from report.model.WAYS (in display order)."""
    srcs = [s for s in bp] + [s for c in comps for s in c.sources]
    ways: list[str] = []
    if any(s.kind in ("vendor", "syndicate") for s in srcs):
        ways.append("vendor")
    relics = [s for s in srcs if s.kind == "relic"]
    if relics:
        ways.append("relic_farmable" if any(s.farmable for s in relics) else "relic_vaulted")
    if any(s.kind in ("node", "transient") for s in srcs):
        ways.append("mission")
    if any(s.kind == "bounty" for s in srcs):
        ways.append("bounty")
    if any(s.kind == "enemy" for s in srcs):
        ways.append("enemy")
    if tradeable and (not ways or ways == ["relic_vaulted"]):
        ways.append("trade")
    if not ways:
        ways.append("market_dojo_quest" if has_recipe else "unknown")
    return ways


def build_report(
    snapshot: Snapshot, codex: Codex, *, anonymize: bool = False, inventory: Inventory | None = None
) -> Report:
    """Turn a profile snapshot into the report every export and guide is built from.

    With an ``inventory``, never-leveled items you already own are marked as owned, so the
    exports and the mastery plan say "level it" instead of "farm it".
    """
    snap = snapshot.anonymized() if anonymize else snapshot
    p = snap.progression
    owned_by_uid = {i.item: i for i in p.items}
    farmable = _farmable_relics(codex)
    notes: list[str] = []

    # -- owned items ---------------------------------------------------------------
    owned = []
    for it in p.items:
        suit = it.category in SUIT_CATEGORIES
        owned.append(
            OwnedItem(
                unique_name=it.item,
                name=it.name,
                category=it.category,
                rank=it.rank,
                xp=it.xp,
                mastery_xp=it.mastery_xp,
                mastered=it.mastered,
                xp_to_30=max(0, xp_for_rank(30, suit) - it.xp),
            )
        )

    # -- missing items (mastery-eligible, never leveled) ----------------------------
    eligible = _eligible_items(codex)
    missing: list[MissingItem] = []
    totals: dict[str, int] = {c: 0 for c in MASTERY_CATEGORIES}
    for uid, name, cat, mr, hidden in eligible:
        if hidden and uid not in owned_by_uid:
            continue
        totals[cat] += 1
        if uid in owned_by_uid:
            continue
        item = codex.item(uid) or {}
        market = item.get("market")
        recipes = codex.recipes_for(uid)
        comps: list[ComponentRow] = []
        if recipes:
            for ing in codex.ingredients(recipes[0]["unique_name"]):
                if not codex.is_component(ing["item"]):
                    continue
                comps.append(
                    ComponentRow(
                        unique_name=ing["item"],
                        name=ing["name"],
                        count=ing["count"],
                        sources=_source_rows(codex, ing["item"], farmable, limit=4),
                    )
                )
        bp = _source_rows(codex, uid, farmable)
        in_arsenal = inventory.owns(uid) if inventory is not None else None
        ways = _ways(bp, comps, bool(market), bool(recipes))
        acquisition = ways_label(ways)
        if in_arsenal:
            acquisition = f"Owned: level it ({acquisition})"
        missing.append(
            MissingItem(
                unique_name=uid,
                name=name,
                category=cat,
                mastery_req=mr,
                above_your_mr=mr > p.mastery_rank,
                acquisition=acquisition,
                tradeable=bool(market),
                market_slug=market["slug"] if market else None,
                blueprint_sources=bp,
                components=comps,
                wiki_url=wiki_url(name),
                owned=in_arsenal,
                ways=ways,
            )
        )
    missing.sort(key=lambda m: (MASTERY_CATEGORIES.index(m.category), m.above_your_mr, m.name))

    # -- categories -------------------------------------------------------------------
    categories = []
    by_cat: dict[str, list] = {}
    for it in p.items:
        by_cat.setdefault(it.category, []).append(it)
    for c in MASTERY_CATEGORIES:
        items = by_cat.get(c, [])
        total = max(totals.get(c, 0), len(items))
        if total == 0:
            continue
        m = sum(1 for i in items if i.mastered)
        categories.append(
            CategoryRow(
                category=c,
                mastered=m,
                leveling=len(items) - m,
                missing=total - len(items),
                total=total,
                percent_mastered=round(100 * m / total, 1),
            )
        )

    # -- star chart -------------------------------------------------------------------
    done = {n.node: n for n in p.nodes}
    nodes = []
    for r in codex.conn.execute(
        # Railjack nodes are only in the table to name void storms: not part of the star chart
        "SELECT id, name, planet, mission_type, faction, level_min, level_max FROM node "
        "WHERE planet <> 'Railjack' ORDER BY system_index, name"
    ):
        n = done.get(r["id"])
        lvl = f"{r['level_min']}-{r['level_max']}" if r["level_min"] is not None else None
        nodes.append(
            NodeRow(
                node=r["id"],
                name=r["name"],
                planet=r["planet"],
                mission_type=r["mission_type"],
                faction=r["faction"],
                level=lvl,
                completes=n.completes if n else 0,
                completed=n is not None,
                steel_path=bool(n and n.steel_path),
            )
        )
    sc_done = sum(1 for n in nodes if n.completed)

    # -- mastery estimate -------------------------------------------------------------
    intrinsic_ranks = sum(v for k, v in p.intrinsics.items() if k.startswith("LPS_"))
    from_intrinsics = intrinsic_ranks * INTRINSIC_MASTERY_PER_RANK
    from_items = sum(i.mastery_xp for i in p.items)
    tau = [n for n in nodes if n.node.startswith(TAU_NODE_PREFIX)]
    origin = [n for n in nodes if not n.node.startswith(TAU_NODE_PREFIX)]
    tau_done = sum(1 for n in tau if n.completed)
    tau_sp_done = sum(1 for n in tau if n.steel_path)
    from_starchart = starchart_mastery(sum(1 for n in origin if n.completed)) + TAU_NODE_MASTERY * tau_done
    from_steel_path = (
        starchart_mastery(sum(1 for n in origin if n.steel_path)) + TAU_NODE_MASTERY * tau_sp_done
    )
    junctions = [n for n in p.nodes if n.node.endswith("Junction")]
    from_junctions = JUNCTION_MASTERY * (len(junctions) + sum(1 for n in junctions if n.steel_path))
    visible = from_items + from_intrinsics
    mastery = MasteryEstimate(
        rank=p.mastery_rank,
        rank_threshold=rank_threshold(p.mastery_rank),
        next_rank_threshold=rank_threshold(p.mastery_rank + 1),
        from_items=from_items,
        from_intrinsics=from_intrinsics,
        visible_total=visible,
        from_starchart=from_starchart,
        from_steel_path=from_steel_path,
        from_junctions=from_junctions,
        junctions_done=len(junctions),
        steel_path_junctions_done=sum(1 for n in junctions if n.steel_path),
        tau_nodes_done=tau_done,
        tau_steel_path_done=tau_sp_done,
        tau_nodes_total=len(tau),
        estimated_total=visible + from_starchart + from_steel_path + from_junctions,
        note="Items and intrinsics are computed from the profile. The estimated total adds star chart and "
        f"Steel Path nodes (Origin system: about {STARCHART_MASTERY_TOTAL // STARCHART_MASTERY_NODES} each, "
        f"{STARCHART_MASTERY_TOTAL:,} for all {STARCHART_MASTERY_NODES}; Tau system: "
        f"{TAU_NODE_MASTERY:,} each) and junctions ({JUNCTION_MASTERY:,} each); it is an estimate, "
        "not the in-game figure.",
    )

    # -- syndicates, achievements, intrinsics, usage ----------------------------------
    name_counts: dict[str, int] = {}
    for a in p.affiliations:
        name_counts[a.name] = name_counts.get(a.name, 0) + 1
    top_ranks = _syndicate_max_ranks(codex)
    syndicates = sorted(
        (
            SyndicateRow(
                tag=a.tag,
                name=syndicate_label(a.name, a.tag, name_counts[a.name] > 1),
                rank=a.title,
                standing=a.standing,
                max_rank=top_ranks.get(a.tag, 30 if a.tag.startswith("RadioLegion") else 5),
            )
            for a in p.affiliations
        ),
        key=lambda s: (-s.rank, -s.standing),
    )
    ch_meta = {
        u.rsplit("/", 1)[-1]: (n, d)
        for u, n, d in codex.conn.execute("SELECT unique_name, name, description FROM challenge")
    }
    achievements = []
    for c in p.challenges:
        name, desc = ch_meta.get(c.name, (_pretty(c.name), None))
        achievements.append(
            AchievementRow(key=c.name, name=name, description=desc or None, progress=c.progress)
        )
    achievements.sort(key=lambda a: a.name.lower())
    # the profile stores the unspent point pools (LPP_*) in thousandths of a point
    intrinsics = [
        IntrinsicRow(
            key=k,
            name=INTRINSIC_NAMES.get(k, _pretty(k)),
            value=v // INTRINSIC_POINT if k.startswith("LPP_") else v,
        )
        for k, v in sorted(p.intrinsics.items())
    ]
    usage = []
    for w in snap.stats.get("Weapons", []) or []:
        t = w.get("type", "")
        if not t:
            continue
        usage.append(
            UsageRow(
                unique_name=t,
                name=codex.name_of(t),
                kills=int(w.get("kills", 0)),
                headshots=int(w.get("headshots", 0)),
                equip_hours=round(float(w.get("equipTime", 0)) / 3600, 1),
                xp=int(w.get("xp", 0)),
            )
        )
    usage.sort(key=lambda u: -u.kills)

    # -- headline ---------------------------------------------------------------------
    items_total = sum(c.total for c in categories)
    mastered_n = sum(c.mastered for c in categories)
    leveling_n = sum(c.leveling for c in categories)
    ident = snap.identity
    age = (snap.taken_at - ident.created_at).days if ident.created_at else None
    headline = Headline(
        mastery_rank=p.mastery_rank,
        account_age_days=age,
        play_time_hours=round(p.play_time_s / 3600, 1) if p.play_time_s else None,
        missions_completed=p.missions_completed,
        items_mastered=mastered_n,
        items_leveling=leveling_n,
        items_missing=len(missing),
        items_total=items_total,
        starchart_done=sc_done,
        starchart_total=len(nodes),
        steel_path_done=sum(1 for n in nodes if n.steel_path),
        syndicates_maxed=sum(1 for s in syndicates if s.rank >= s.max_rank),
        achievements_tracked=len(achievements),
    )
    if inventory is None and "inventory" not in snap.coverage:
        notes.append(
            "No inventory loaded, so this report can't tell what you own: 'missing' means never leveled, which "
            "includes items you own but never used. Load one with `openwarframe inventory grab` or "
            "`openwarframe inventory import <file>`."
        )

    stamps = [
        SourceStamp(source=r["source"], version=r["version"], fetched_at=r["fetched_at"])
        for r in codex.versions()
    ]
    stamps.append(
        SourceStamp(source="profile", version=snap.schema_version, fetched_at=snap.taken_at.isoformat())
    )
    return Report(
        generated_at=datetime.now(UTC),
        snapshot_taken_at=snap.taken_at,
        coverage=list(snap.coverage)
        + (["inventory"] if inventory is not None and "inventory" not in snap.coverage else []),
        identity=Identity(
            display_name=ident.display_name,
            platform=ident.platform,
            clan=ident.clan,
            created_at=ident.created_at,
            anonymized=anonymize,
        ),
        headline=headline,
        mastery=mastery,
        categories=categories,
        owned=owned,
        missing=missing,
        nodes=nodes,
        syndicates=syndicates,
        achievements=achievements,
        intrinsics=intrinsics,
        usage=usage,
        sources=stamps,
        notes=notes,
    )
