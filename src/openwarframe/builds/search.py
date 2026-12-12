"""Find the mods that give a gun the most sustained damage against a target.

Greedy fill of the 8 slots, then swaps until no single swap helps. Damage is close to a
product of independent factors (base damage, multishot, crit, elements, fire rate), so this
finds the same build as trying every combination on the weapons checked in the tests, in a
fraction of the time.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from . import incarnon as inc
from .arcanes import (
    HEAD_ONLY,
    HEAVY_ONLY,
    STATUS_TRIGGERED,
    WEAPON_SCORED,
    load_weapon_arcanes,
    weapon_effect,
)
from .damage import Result, Totals, add_up, best_order, tau_note
from .enemy import Enemy, enemy_for
from .mods import ELEMENTS, GunMod, ModEffect, fits, load_gun_mods, riven_mod
from .weapons import Gun, load_gun

SLOTS = 8  # general slots
EXILUS_SLOTS = 1  # one more, for an exilus-capable mod only (isUtility)


def _slots_ok(picks) -> bool:
    """At most 8 general mods plus one exilus-capable mod."""
    return len(picks) <= SLOTS + EXILUS_SLOTS and sum(1 for p in picks if not p.mod.utility) <= SLOTS


CAPACITY = 60  # with an Orokin Catalyst / Orokin Reactor equivalent
# melee: a stance in a slot of matching polarity adds 10 capacity (5 otherwise), like an aura
STANCE_CAPACITY = 10
# pairs the game won't equip together beyond "same mod, other variant" (wiki infoboxes)
CONFLICTS = {
    frozenset(("Berserker Fury", "Fury")),
    frozenset(("Berserker Fury", "Primed Fury")),
    frozenset(("Galvanized Chamber", "Split Chamber")),
    frozenset(("Galvanized Chamber", "Split Flights")),
    frozenset(("Split Chamber", "Split Flights")),
    frozenset(("Galvanized Diffusion", "Barrel Diffusion")),
    frozenset(("Galvanized Hell", "Hell's Chamber")),
    frozenset(("Galvanized Aptitude", "Rifle Aptitude")),
    frozenset(("Galvanized Savvy", "Shotgun Savvy")),
    frozenset(("Galvanized Shot", "Sure Shot")),
    frozenset(("Galvanized Scope", "Argon Scope")),
    frozenset(("Galvanized Crosshairs", "Hydraulic Crosshairs")),
    frozenset(("Galvanized Acceleration", "Fatal Acceleration")),
}


@dataclass
class Pick:
    mod: GunMod
    rank: int
    effect: ModEffect
    owned: bool | None  # None: no inventory loaded


def clash(a: GunMod, b: GunMod) -> bool:
    if a.unique_name == b.unique_name or a.exclusive == b.exclusive:
        return True
    return frozenset((a.name, b.name)) in CONFLICTS or frozenset((a.exclusive, b.exclusive)) in CONFLICTS


def _score(
    gun: Gun, picks: list[Pick], target: str | None, stacks: bool, enemy: Enemy | None = None
) -> tuple[float, Result, list[int]]:
    t = totals_for(gun, picks, stacks, enemy)
    r, order = best_order(gun, t, target, enemy)
    return r.effective_dps, r, order


def totals_for(gun: Gun, picks: list[Pick], stacks: bool, enemy: Enemy | None = None) -> Totals:
    """Everything the damage model adds up for these mods on this gun, elements in slot order
    (the build workbench evaluates that order as placed; the search tries every order)."""
    locked = any(p.mod.locks_fire_rate for p in picks)
    t = add_up([p.effect for p in picks], stacks=stacks, fire_rate_locked=locked)
    if gun.slot == "MELEE":
        t.sums["combo"] = gun.combo
        t.sums["gladiator"] = sum(1 for p in picks if p.mod.name.startswith("Gladiator "))
        t.sums["heavy"] = 1.0 if gun.heavy else 0.0
    t.sums["extra_status"] = gun.extra_status
    if gun.head:
        t.sums["headshot"] = 1.0
        for k, v in t.head.items():
            t.sums[k] = t.sums.get(k, 0.0) + v
        if enemy is not None:
            t.sums["head_mult"], t.sums["headcrit"] = enemy.head_mult, float(enemy.headcrit)
    for k, v in gun.arcane.items():  # the weapon arcane: its element goes after the mods'
        if k in ELEMENTS:
            t.elements.append((k, v))
        else:
            t.sums[k] = t.sums.get(k, 0.0) + v
    for k, v in gun.bonus.items():  # Incarnon form and evolutions
        t.sums[k] = t.sums.get(k, 0.0) + v
    return t


def forma_needed(picks: list[Pick]) -> int | None:
    """Slots to polarize (Forma) so the mods fit in 60; None if they can't fit at all.

    A slot whose polarity matches the mod halves its drain (rounded up). Polarize the
    costliest mods first.
    """
    cap = CAPACITY + (STANCE_CAPACITY if any(p.mod.slot == "MELEE" for p in picks) else 0)
    drains = sorted((p.mod.drain(p.rank) for p in picks), reverse=True)
    total = sum(drains)
    n = 0
    for d in drains:
        if total <= cap:
            return n
        total -= d - (d + 1) // 2
        n += 1
    return n if total <= cap else None


def _fits_capacity(picks: list[Pick]) -> bool:
    return forma_needed(picks) is not None


def candidates(gun: Gun, mods: list[GunMod], owned: dict[str, int] | None) -> list[Pick]:
    """Mods that fit, at max rank (or the best rank you own when ``owned`` is given)."""
    out = []
    for m in mods:
        if not fits(m, gun.cls):
            continue
        if owned is not None:
            if m.unique_name not in owned:
                continue
            rank = min(owned[m.unique_name], m.max_rank)
        else:
            rank = m.max_rank
        e = m.effect(rank)
        if not e.stats and not e.stacks:
            continue  # nothing the damage model counts
        out.append(Pick(m, rank, e, None if owned is None else True))
    return out


def search(
    gun: Gun,
    pool: list[Pick],
    target: str | None,
    stacks: bool,
    enemy: Enemy | None = None,
    fixed: tuple[Pick, ...] = (),
) -> list[Pick]:
    """``fixed``: mods that stay in (a Riven); the search fills the other slots around them."""
    fixed = tuple(fixed)
    pool = [p for p in pool if not any(clash(p.mod, f.mod) for f in fixed)]

    def score(c: list[Pick]) -> float:
        return _score(gun, [*fixed, *c], target, stacks, enemy)[0]

    def ok(c: list[Pick]) -> bool:
        full = [*fixed, *c]
        return _slots_ok(full) and _fits_capacity(full) and not _clashes(full)

    chosen: list[Pick] = []
    while len(fixed) + len(chosen) < SLOTS + EXILUS_SLOTS:
        base = score(chosen) if chosen or fixed else 0.0
        best, gain = None, 0.0
        for p in pool:
            if any(clash(p.mod, c.mod) for c in chosen) or not ok([*chosen, p]):
                continue
            s = score([*chosen, p])
            if s - base > gain + 1e-9:
                best, gain = p, s - base
        if best is None:
            break
        chosen.append(best)
    elemental = _best_per_element(pool)
    room = SLOTS + EXILUS_SLOTS - len(fixed)
    improved = True
    while improved:
        improved = False
        cur = score(chosen)
        for trial in _neighbours(chosen, pool, elemental, room):
            if not ok(trial):
                continue
            s = score(trial)
            if s > cur * (1 + 1e-6):
                chosen, cur, improved = trial, s, True
    return [*fixed, *chosen]


ELEMENT_KEYS = (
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


def _best_per_element(pool: list[Pick]) -> list[Pick]:
    """The strongest mod for each element: pairs of these can form a combined element."""
    best: dict[str, Pick] = {}
    for p in pool:
        for k in ELEMENT_KEYS:
            v = p.effect.stats.get(k, 0.0)
            if v and (k not in best or v > best[k].effect.stats.get(k, 0.0)):
                best[k] = p
    return list({id(p): p for p in best.values()}.values())


def _clashes(picks: list[Pick]) -> bool:
    return any(clash(a.mod, b.mod) for i, a in enumerate(picks) for b in picks[i + 1 :])


def _neighbours(
    chosen: list[Pick], pool: list[Pick], elemental: list[Pick], slots: int = SLOTS + EXILUS_SLOTS
):
    """Builds one move away: add or swap one mod, or put in two elemental mods at once.

    Two at once matters: a combined element (Corrosive = Toxin + Electricity) only pays off
    when both halves are in, and either half alone can score worse than what it replaces.
    """
    room = len(chosen) < slots
    for p in pool:
        if p in chosen:
            continue
        if room:
            yield [*chosen, p]
        for i in range(len(chosen)):
            yield [*chosen[:i], p, *chosen[i + 1 :]]
    pairs = [
        (a, b)
        for i, a in enumerate(elemental)
        for b in elemental[i + 1 :]
        if a not in chosen and b not in chosen
    ]
    n = len(chosen)
    for a, b in pairs:
        free = slots - n
        if free >= 2:
            yield [*chosen, a, b]
        if free >= 1:
            for i in range(n):
                yield [*chosen[:i], *chosen[i + 1 :], a, b]
        for i in range(n):
            for k in range(i + 1, n):
                rest = [c for x, c in enumerate(chosen) if x not in (i, k)]
                yield [*rest, a, b]


def _why(p: Pick) -> str:
    melee = p.mod.slot == "MELEE"
    labels = {
        "fire_rate": "attack speed" if melee else "fire rate",
        "combo_crit": "crit chance per combo multiplier",
        "combo_status": "status chance per combo multiplier",
        "per_status_damage": "damage per status type on the target",
    }
    labels.update(
        headshot_bonus="headshot multiplier",
        body_damage="body shot damage",
        weak_point_damage="weak point damage",
        weak_point_crit="weak point crit chance",
        heavy_crit_chance="crit chance on heavy attacks",
        bow_fire_rate="fire rate on bows",
    )

    def label(k: str) -> str:
        head = k.startswith("head:")
        k = k.removeprefix("head:")
        return labels.get(k, k.replace("_", " ")) + (" on weak point hits" if head else "")

    bits = []
    for k, v in p.effect.stats.items():
        if k == "lock_multishot":
            bits.append("multishot can't be modded")
        elif k.startswith("bane:"):
            bits.append(f"x{1 + v:.2f} {k.split(':', 1)[1]} damage")
        else:
            bits.append(f"{'+' if v >= 0 else ''}{round(v * 100)}% {label(k)}")
    for k, (per, n) in p.effect.stacks.items():
        kill = "weak point kill" if k.startswith("head:") else "on-kill"
        bits.append(
            f"+{round(per * 100)}% {label(k).removesuffix(' on weak point hits')} per {kill} stack (up to {n})"
        )
    return ", ".join(bits)


def suggest(
    conn: sqlite3.Connection,
    uid: str,
    *,
    target: str | None = None,
    owned: dict[str, int] | None = None,
    stacks: bool = True,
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
    """The suggested build for one gun or melee weapon, ready for the app.

    ``extra_status`` counts status types other sources (abilities, your other weapons, the squad)
    keep on the target, for Condition Overload and the Galvanized mods.

    Melee: ``combo`` is the combo multiplier (1 to 12) that Blood Rush, Weeping Wounds and the
    Gladiator set read; ``attack``: "heavy" judges one heavy attack at that combo instead of
    normal hits.

    ``aim``: "head" lands every hit on the head (a weak point): the head multiplier, crit
    headshots, and mods and arcanes that work on weak point hits or kills.

    ``arcane``: the weapon arcane's name; None picks the best of the ones that can be scored,
    "none" leaves the slot empty.

    ``riven``: your Riven's stats, one per line as the game shows them on the maxed mod
    ("+152.3% Critical Chance", "x0.62 Damage to Grineer"); it stays in a slot and the other
    mods are picked around it. ``riven_drain``: its drain at max rank.

    ``incarnon``: "off", "normal" (evolution perks on the normal attack) or "form" (the Incarnon
    form with its perks); None: "form" for weapons born Incarnon, "off" for Genesis weapons.
    ``perks``: tier -> perk name; tiers left out get the best scored perk.

    ``level``: none (no armor), normal (level 35) or sp (Steel Path, level 135); ``stripped``:
    the enemy's armor is already gone (abilities, squad).
    """
    gun = load_gun(conn, uid)
    gun.extra_status = max(0.0, min(16.0, float(extra_status)))
    gun.head = aim == "head"
    if gun.slot == "MELEE":
        gun.combo = max(1.0, min(13.0, float(combo)))
        gun.heavy = attack == "heavy" and gun.heavy_mult > 0
    mods = load_gun_mods(conn)
    target = None if target in (None, "", "none") else target
    enemy = enemy_for(target, level, stripped)
    pool = candidates(gun, mods, owned)
    found = inc.lookup(gun.name)
    if found and found[1]["slot"] != gun.slot:
        found = None
    mode = "off"
    inc_tiers: dict[int, list[dict]] = {}
    picks_inc: dict[int, dict] = {}
    if found:
        _fam, entry, vi = found
        mode = incarnon if incarnon in ("off", "normal", "form") else ("off" if entry["genesis"] else "form")
        if mode == "form" and not inc.can_form(entry):
            mode = "normal"
        inc_tiers = inc.tiers(entry)
    base_gun = gun
    rv = riven_mod(riven, gun.slot, riven_drain)
    fixed: tuple[Pick, ...] = ()
    riven_unused: list[str] = []
    if rv:
        rmod, riven_unused = rv
        fixed = (Pick(rmod, rmod.max_rank, rmod.effect(), True if owned is not None else None),)
    wanted = {int(k): v for k, v in (perks or {}).items() if v}
    if mode != "off":

        def with_perks(ps: dict[int, dict]) -> Gun:
            return inc.apply(base_gun, entry, vi, form=mode == "form", perks=list(ps.values()), stacks=stacks)

        def best_perks(mods_now: list[Pick]) -> dict[int, dict]:
            ps = {
                t: next((p for p in opts if p["name"] == wanted.get(t)), None)
                for t, opts in inc_tiers.items()
            }
            ps = {t: p for t, p in ps.items() if p}
            for t, opts in sorted(inc_tiers.items()):
                if t in ps:
                    continue
                best, best_s = None, None
                for p in opts:
                    if not p["effect"]:
                        continue
                    trial = with_perks({**ps, t: p})
                    sc_ = _score(trial, mods_now, target, stacks, enemy)[0]
                    if best_s is None or sc_ > best_s * (1 + 1e-9):
                        best, best_s = p, sc_
                if best:
                    ps[t] = best
            return ps

        picks_inc = best_perks(list(fixed))
        gun = with_perks(picks_inc)
        chosen = search(gun, pool, target, stacks, enemy, fixed)
        again = best_perks(chosen)
        if [p["name"] for p in again.values()] != [p["name"] for p in picks_inc.values()]:
            picks_inc = again
            gun = with_perks(picks_inc)
            chosen = search(gun, pool, target, stacks, enemy, fixed)
    else:
        chosen = search(gun, pool, target, stacks, enemy, fixed)
    arcanes = load_weapon_arcanes(conn, gun.slot, gun.holster)
    picked = _pick_arcane(gun, arcanes, arcane, chosen, target, stacks, enemy, owned)
    if picked and gun.arcane:
        chosen = search(gun, pool, target, stacks, enemy, fixed)  # the arcane can change the best mods
        if not _arcane_triggers(picked, _score(gun, chosen, target, stacks, enemy)[1]):
            gun.arcane = {}
            chosen = search(gun, pool, target, stacks, enemy, fixed)
            picked = None if arcane is None else picked
    score, result, order = _score(gun, chosen, target, stacks, enemy)
    saved, gun.arcane = gun.arcane, {}
    unmodded = _score(gun, [], target, stacks, enemy)[1]
    gun.arcane = saved
    # put elemental mods in the order that gives the best combination, others first
    el_picks = [p for p in chosen if any(k in p.effect.stats for k in _ELEMENT_KEYS)]
    others = [p for p in chosen if p not in el_picks]
    t = add_up(
        [p.effect for p in chosen], stacks=stacks, fire_rate_locked=any(p.mod.locks_fire_rate for p in chosen)
    )
    el_order = _picks_in_element_order(el_picks, t, order)
    ordered = others + el_order
    upgrade = None
    if owned is not None:
        full = candidates(gun, mods, None)
        better = search(gun, full, target, stacks, enemy, fixed)
        gain_best = None
        for p in better:
            if p.mod.unique_name in owned:
                continue
            # into a free slot, or in place of one of the mods you have
            options = [chosen] if len(chosen) < SLOTS + EXILUS_SLOTS else []
            options += [chosen[:i] + chosen[i + 1 :] for i in range(len(chosen)) if chosen[i] not in fixed]
            for rest in options:
                if (
                    any(clash(p.mod, c.mod) for c in rest)
                    or not _fits_capacity([*rest, p])
                    or not _slots_ok([*rest, p])
                ):
                    continue
                s = _score(gun, [*rest, p], target, stacks, enemy)[0]
                if s > score * 1.001 and (gain_best is None or s > gain_best[1]):
                    gain_best = (p, s)
        if gain_best:
            upgrade = {"name": gain_best[0].mod.name, "gain": f"+{round((gain_best[1] / score - 1) * 100)}%"}
    drain = sum(p.mod.drain(p.rank) for p in chosen)
    utility = [p for p in ordered if p.mod.utility]
    exilus = min(utility, key=lambda p: p.mod.drain(p.rank)) if utility else None
    forma = forma_needed(chosen) or 0
    cap = CAPACITY + (STANCE_CAPACITY if gun.slot == "MELEE" else 0)
    if gun.heavy:
        ranked = "Ranked by the damage of one heavy attack, direct hit plus its status damage over time" + (
            ""
            if enemy.level is None
            else f", to a level {enemy.level} {enemy.unit}"
            + (
                f" ({round(enemy.armor):,} armor{', already stripped' if enemy.stripped else ''})"
                if enemy.armor
                else ""
            )
        )
    elif enemy.level is None:
        ranked = "Ranked by damage per second against a target without armor or shields"
    else:
        pools = [f"{round(enemy.health):,} health"]
        if enemy.shields:
            pools.append(f"{round(enemy.shields):,} shields")
        if enemy.armor:
            pools.append(f"{round(enemy.armor):,} armor" + (", already stripped" if enemy.stripped else ""))
        ranked = (
            f"Ranked by time to kill a level {enemy.level} {enemy.unit} ({', '.join(pools)}): shields first "
            "(Toxin goes straight to health), then health; direct hits plus status damage over time, with "
            "Corrosive and Heat stripping armor, Magnetic raising shield damage and Viral raising health damage"
        )
    notes = [
        ranked + ".",
        "Not counted: shield regeneration and the Magnetic shield-break burst, weak points other than the head; "
        "Heat is counted per proc, though in long fights its stacks keep growing.",
        f"Mod drain {drain} against {cap} capacity with an Orokin Catalyst"
        + (" and a stance in a matching slot" if gun.slot == "MELEE" else "")
        + (
            f": polarize {forma} slot{'s' if forma != 1 else ''} with Forma to match the costliest mods."
            if forma
            else "."
        ),
    ]
    if gun.slot != "MELEE" and any("per_status_damage" in p.effect.stats for p in chosen):
        notes.append(
            f"{result.status_types:.1f} status types on the target for the damage per status type"
            + (f" ({gun.extra_status:g} from other sources)" if gun.extra_status else "")
            + "."
        )
    if gun.slot == "MELEE":
        notes.append(
            f"Melee is judged at a {gun.combo:g}x combo multiplier (Blood Rush, Weeping Wounds and the Gladiator "
            f"set read it; it doesn't raise normal attack damage)"
            + (
                f", with {result.status_types:.1f} status types on the target for Condition Overload"
                + (f" ({gun.extra_status:g} from other sources)" if gun.extra_status else "")
                if any("per_status_damage" in p.effect.stats for p in chosen)
                else ""
            )
            + (
                f". A heavy attack deals x{gun.heavy_mult:g} this weapon's normal damage, times the combo "
                f"multiplier, and spends the combo; the time to build it again isn't counted. Wind-up "
                f"{result.windup:.2f} s (attack speed doesn't change it)."
                if gun.heavy
                else ". Damage per second uses the weapon's attack speed; real hits per second depend on the "
                "stance, so compare builds of this weapon rather than with guns."
            )
        )
    if gun.head:
        notes.append(
            f"Every hit lands on the head: x{enemy.head_mult:g} on this enemy"
            + ("" if enemy.headcrit else ", and its head doesn't take the extra crit headshot bonus")
            + f", x{result.location_mult:.2f} with headshot mods. Crits on the head get x2 on the crit multiplier"
            " (not on status ticks). Mods and arcanes that work on weak point hits or kills count as active, and "
            "scopes' \"when Aiming\" as met. Area damage can't headshot, so explosive weapons score too high here."
        )
    if mode != "off":
        if mode == "form" and gun.slot == "MELEE":
            notes.append(
                "Incarnon form: Evolution I's bonus is counted as always up (it lasts 90 to 180 s after a "
                "heavy attack at a 6x combo); its spectral projectiles and fields aren't."
            )
        elif mode == "form":
            notes.append(
                "Incarnon form: the form's own damage, crit, status, fire rate and multishot, with mods as "
                "usual, firing its charges without reloads (charge it with "
                + str((entry.get("charge") or {}).get("by") or "weak point hits")
                + "). An area part of the shot is added to the hit at full strength; chains, ricochets "
                "and bounces aren't counted."
            )
        else:
            notes.append("Incarnon evolutions on the normal attack.")
        skipped = [p["name"] for p in picks_inc.values() if not p["effect"]]
        if skipped:
            notes.append("Evolution perks shown but not counted: " + ", ".join(skipped) + ".")
    if fixed:
        notes.append(
            "Your Riven stays in a slot and the other mods are picked around it"
            + (f"; not counted: {', '.join(riven_unused)}." if riven_unused else ".")
        )
    if picked is not None:
        notes.append(
            f"Arcane: {picked.name}"
            + (
                (" at full stacks." if "tack" in picked.text() or "up to" in picked.text() else ".")
                if gun.arcane
                else " is shown but not counted: its effect depends on things the model doesn't track."
            )
        )
    if stacks and any(p.effect.stacks for p in chosen):
        notes.append("On-kill stacks are counted at their maximum, as in steady fighting.")
    cond = sorted({c for p in chosen for c in p.effect.conditional})
    if cond:
        notes.append("Not counted: " + "; ".join(cond[:4]) + ("…" if len(cond) > 4 else ""))
    if tau_note(result):
        notes.append(tau_note(result))
    return {
        "weapon": gun.name,
        "slot": gun.slot,
        "target": target,
        "mods": [
            {
                "id": p.mod.unique_name,
                "name": p.mod.name,
                "rank": p.rank,
                "max_rank": p.mod.max_rank,
                "drain": p.mod.drain(p.rank),
                "owned": p.owned,
                "exilus": p is exilus,
                "why": _why(p),
            }
            for p in ordered
        ],
        "stats": result.as_dict(),
        "unmodded": unmodded.as_dict(),
        "elements": sorted(((k, v) for k, v in result.by_type.items()), key=lambda kv: -kv[1]),
        "upgrade": upgrade,
        "forma": forma,
        "attack": "heavy" if gun.heavy else "normal",
        "can_heavy": gun.heavy_mult > 0,
        "arcane": (
            {
                "id": picked.unique_name,
                "name": picked.name,
                "text": "\n".join(dict.fromkeys(picked.text().split("\n"))),  # the data repeats lines
                "counted": bool(gun.arcane),
            }
            if picked
            else None
        ),
        "riven": {"lines": len(fixed[0].mod.ranks[0]), "unused": riven_unused} if fixed else None,
        "incarnon": (
            {
                "family": found[0],
                "genesis": entry["genesis"],
                "mode": mode,
                "can_form": inc.can_form(entry),
                "form_skip": entry.get("form_skip"),
                "evo1": entry.get("evo1", ""),
                "page": entry["page"],
                "tiers": [
                    {
                        "tier": t,
                        "chosen": picks_inc[t]["name"] if t in picks_inc else None,
                        "auto": t not in wanted,
                        "options": [
                            {
                                "name": p["name"],
                                "text": p["text"],
                                "counted": bool(p["effect"]),
                                "counts": inc.describe(inc.perk_effect(p, vi)),
                            }
                            for p in opts
                        ],
                    }
                    for t, opts in sorted(inc_tiers.items())
                ],
            }
            if found
            else None
        ),
        "arcane_options": [{"name": a.name, "scored": a.name in WEAPON_SCORED} for a in arcanes],
        "notes": notes,
    }


_ELEMENT_KEYS = (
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


def _picks_in_element_order(el_picks: list[Pick], t: Totals, order: list[int]) -> list[Pick]:
    """Elemental mods in the slot order the best combination needs."""
    wanted = [t.elements[i][0] for i in order]
    out, left = [], list(el_picks)
    for el in wanted:
        for p in left:
            if el in p.effect.stats:
                out.append(p)
                left.remove(p)
                break
    return out + left


def _arcane_triggers(a, result: Result) -> bool:
    """Status-triggered arcanes (Primary Blight: Toxin) need that element in the build itself."""
    el = STATUS_TRIGGERED.get(a.name)
    return el is None or result.by_type.get(el, 0.0) > 0


def _pick_arcane(gun: Gun, arcanes, wanted: str | None, chosen, target, stacks, enemy, owned=None):
    """Set ``gun.arcane`` and return the arcane: the one named, or the best scored one (of the
    ones you own, when ``owned`` is given)."""
    gun.arcane = {}
    if wanted == "none" or not arcanes:
        return None
    if wanted:
        for a in arcanes:
            if a.name == wanted or a.unique_name == wanted:
                gun.arcane = weapon_effect(a) if a.name in WEAPON_SCORED or weapon_effect(a) else {}
                if (a.name in HEAVY_ONLY and not gun.heavy) or (a.name in HEAD_ONLY and not gun.head):
                    gun.arcane = {}
                return a
        return None
    base = _score(gun, chosen, target, stacks, enemy)[0]
    best, best_s = None, base * 1.001
    for a in arcanes:
        if a.name not in WEAPON_SCORED or (a.name in HEAVY_ONLY and not gun.heavy):
            continue
        if a.name in HEAD_ONLY and not gun.head:
            continue
        if owned is not None and a.unique_name not in owned:
            continue
        eff = weapon_effect(a)
        if not eff:
            continue
        gun.arcane = eff
        sc, r, _ = _score(gun, chosen, target, stacks, enemy)
        if sc > best_s and _arcane_triggers(a, r):
            best, best_s = a, sc
    gun.arcane = weapon_effect(best) if best else {}
    return best
