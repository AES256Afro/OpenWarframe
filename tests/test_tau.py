"""Update 45 (Tau): Tau nodes, factions and mastery, Live names, Sensate mods and the combined
Tau damage types. No network."""

from __future__ import annotations

import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from openwarframe.account import parse_profile
from openwarframe.app.live import STANDING_NAMES, build_live
from openwarframe.builds import damage, frames, mods
from openwarframe.builds.enemy import Enemy
from openwarframe.builds.weapons import Gun
from openwarframe.codex import Codex, CodexPayloads, build_codex
from openwarframe.codex.names import mission_label
from openwarframe.guide.mastery import starchart_units, steel_path_units
from openwarframe.report import build_report
from openwarframe.report.build import starchart_mastery

from .test_codex_build import _drops, _pe, _plus


def _region(uid: str, name: str, system: str, index: int, mission: int, faction: int) -> dict:
    return {
        "uniqueName": uid,
        "name": name,
        "systemName": system,
        "systemIndex": index,
        "missionIndex": mission,
        "factionIndex": faction,
        "minEnemyLevel": 70,
        "maxEnemyLevel": 75,
        "masteryReq": 0,
    }


def _codex(tmp_path: Path) -> Codex:
    pe = _pe()
    # as the export has them: Fornax in capitals, a stray space on Coral, Racket's mission type
    # (index 47) missing from the community export
    pe.manifests["ExportRegions"]["ExportRegions"] += [
        _region("TauNode124", "SURVIVAL", "FORNAX", 25, 2, 11),
        _region("TauNode120", "Racket", "FORNAX", 25, 47, 11),
        _region("TauNode155", "Coral ", "Perita", 26, 8, 10),
    ]
    path = tmp_path / "codex.sqlite"
    conn = sqlite3.connect(path)
    build_codex(conn, CodexPayloads(public_export=pe, plus=_plus(), drops=_drops(), market=[]))
    conn.close()
    return Codex(path)


def test_tau_nodes_get_clean_names_factions_and_mission_types(tmp_path: Path):
    cx = _codex(tmp_path)
    rows = {
        r[0]: r[1:]
        for r in cx.conn.execute(
            "SELECT id, name, planet, mission_type, faction FROM node WHERE id LIKE 'Tau%'"
        )
    }
    assert rows["TauNode124"] == ("Survival", "Fornax", "Survival", "Fornax Drowners")
    assert rows["TauNode120"] == ("Racket", "Fornax", "RACKET", "Fornax Drowners")
    assert rows["TauNode155"][:2] == ("Coral", "Perita") and rows["TauNode155"][3] == "Sump Dazannah"
    assert mission_label("RACKET") == "Racket" and mission_label("MT_CONVOY_DEFENSE") == "Convoy"


def _profile() -> dict:
    return {
        "Results": [
            {
                "DisplayName": "Tester",
                "PlayerLevel": 3,
                "Missions": [
                    {"Tag": "SolNode94", "Completes": 2, "Tier": 1},
                    {"Tag": "TauNode124", "Completes": 1, "Tier": 1},
                    {"Tag": "TauNode120", "Completes": 1},
                ],
                "Affiliations": [{"Tag": "TauFornaxSyndicate", "Standing": 5000, "Title": 1}],
            }
        ],
        "Stats": {},
    }


def test_tau_nodes_count_1000_mastery_each(tmp_path: Path):
    cx = _codex(tmp_path)
    snap = parse_profile(_profile(), codex=cx, taken_at=datetime(2026, 12, 12, tzinfo=UTC))
    r = build_report(snap, cx)
    m = r.mastery
    assert (m.tau_nodes_done, m.tau_steel_path_done, m.tau_nodes_total) == (2, 1, 3)
    # the Origin node keeps the average; each Tau node is 1,000, again on the Steel Path
    assert m.from_starchart == starchart_mastery(1) + 2000
    assert m.from_steel_path == starchart_mastery(1) + 1000
    assert "Tau system: 1,000 each" in m.note
    # the plan lists the Tau nodes left by name, 1,000 each
    tau = [(u.label, u.mastery) for u in starchart_units(r) if "(" in u.label]
    assert tau == [("Coral (Perita)", 1000)]
    sp = [
        u.label for u in steel_path_units(r) if u.label.endswith("(Steel Path)") and "Junction" not in u.label
    ]
    assert sp == ["Racket (Fornax) (Steel Path)", "Coral (Perita) (Steel Path)"]
    fornax = next(s for s in r.syndicates if s.tag == "TauFornaxSyndicate")
    assert fornax.name == "Fornax Alliance" and fornax.max_rank == 5


class _World:
    def __init__(self, ws: dict) -> None:
        self.ws = ws

    def get_json(self, url: str, **_):
        return self.ws


def test_live_names_tau_fissures(tmp_path: Path):
    cx = _codex(tmp_path)
    now = 1_800_000_000_000
    exp = {"$date": {"$numberLong": str(now + 30 * 60000)}}
    world = {
        "ActiveMissions": [
            {"Node": "TauNode124", "MissionType": "MT_SURVIVAL", "Modifier": "VoidT6", "Expiry": exp},
            # the Manifold 90-BF Survival: not in the region list, still a fissure node
            {
                "Node": "TauNode125",
                "MissionType": "MT_SURVIVAL",
                "Modifier": "VoidT6",
                "Expiry": exp,
                "Hard": True,
            },
        ]
    }
    data = {"items": [], "relics": [], "resources": [], "meta": {}}
    live = build_live(cx.conn, data, _World(world), now_ms=now, log_path=tmp_path / "none.log")
    assert [f["where"] for f in live["fissures"]] == ["Survival (Fornax)", "Survival (Fornax)"]
    assert {f["tier"] for f in live["fissures"]} == {"Omnia"}
    assert {f["faction"] for f in live["fissures"]} == {"Fornax Drowners"}
    assert STANDING_NAMES["Taufornax"] == "Fornax Alliance" and STANDING_NAMES["Glaive"] == "Cleaving Glaive"


# -- builds --------------------------------------------------------------------------------


def gun(**kw) -> Gun:
    base = dict(
        unique_name="/G", name="Testgun", slot="PRIMARY", holster="RIFLE", parent=None,
        damage={"slash": 100.0}, crit_chance=0.2, crit_multiplier=2.0, status_chance=0.1,
        fire_rate=10.0, multishot=1.0, magazine=30, reload=2.0,
    )  # fmt: skip
    base.update(kw)
    return Gun(**base)


def eff(**stats) -> mods.ModEffect:
    return mods.ModEffect(stats=dict(stats))


def test_sensate_mod_text_parses_as_tau():
    assert mods.parse_line("+90% <DT_SENTIENT_COLOR>Tau Damage") == ("tau", 0.9)
    assert mods.parse_line("x1.33 Damage to Sentients") == pytest.approx(("bane:Sentient", 0.33))


def test_tau_mod_adds_tau_and_combines_with_an_ips_mod():
    g = gun(damage={"impact": 50.0, "slash": 50.0})
    # alone: Tau like an element, 90% of the base total
    r = damage.evaluate(g, damage.add_up([eff(tau=0.9)], stacks=False))
    assert r.by_type == pytest.approx({"impact": 50.0, "slash": 50.0, "tau": 90.0}) and r.tau_partner is None
    # with a Slash mod: Rend = Tau + the Slash mod's bonus; base Slash stays; the total is kept
    r = damage.evaluate(g, damage.add_up([eff(slash=1.2), eff(tau=0.9)], stacks=False))
    assert r.by_type == pytest.approx({"impact": 50.0, "slash": 50.0, "rend": 90.0 + 60.0})
    assert r.tau_partner == "slash" and sum(r.by_type.values()) == pytest.approx(50 + 50 * 2.2 + 90)
    # two IPS mods: the first in slot order takes the Tau
    r = damage.evaluate(g, damage.add_up([eff(impact=1.2), eff(slash=1.2), eff(tau=0.9)], stacks=False))
    assert r.by_type == pytest.approx({"impact": 50.0, "slash": 110.0, "bind": 150.0})
    # a Puncture mod on a gun with no base Puncture adds nothing and makes no Marrow
    r = damage.evaluate(g, damage.add_up([eff(puncture=1.2), eff(tau=0.9)], stacks=False))
    assert "marrow" not in r.by_type and r.by_type["tau"] == pytest.approx(90.0)
    assert damage.tau_note(damage.evaluate(g, damage.add_up([eff(slash=1.2), eff(tau=0.9)], stacks=False)))


def test_tau_faction_modifiers():
    g = gun()  # 100 Slash; crit average 1 + 0.2 x (2 - 1) = 1.2
    tau = damage.add_up([eff(tau=0.9)], stacks=False)
    assert damage.evaluate(g, tau).per_shot == pytest.approx(190 * 1.2)
    assert damage.evaluate(g, tau, "Sump Dazannah").per_shot == pytest.approx((100 + 90 * 1.5) * 1.2)
    # Rend has no faction modifier, so against Sump Dazannah it loses Tau's x1.5
    rend = damage.add_up([eff(slash=1.2), eff(tau=0.9)], stacks=False)
    assert damage.evaluate(g, rend, "Sump Dazannah").per_shot == pytest.approx((100 + 210) * 1.2)
    # Fornax Drowners: Cold and Electricity x1.5, Toxin x0.5; "Damage to Sentients" counts on them
    t = damage.add_up([eff(**{"bane:Sentient": 0.33})], stacks=False)
    assert damage.evaluate(g, t, "Fornax Drowners").per_shot == pytest.approx(100 * 1.2 * 1.33)
    assert damage.evaluate(g, t, "Sentient").per_shot == pytest.approx(100 * 1.2 * 1.33)
    assert damage.FACTION_MODIFIERS["Fornax Drowners"] == {"cold": 1.5, "electricity": 1.5, "toxin": 0.5}


def test_tau_status_vulnerability_stacks():
    # 100 Slash + 100 Tau, 0.1 status x 10/s x uptime 30 / (10 x 2 + 30) = 0.6 procs/s, half Tau:
    # a = 0.3 x 8 = 2.4 stacks before feedback, n = 2.4 / (1 - 0.24)
    g = gun(crit_chance=0.0)
    r = damage.evaluate(g, damage.add_up([eff(tau=1.0)], stacks=False), enemy=Enemy(None, 0.0))
    assert r.tau_stacks == pytest.approx(2.4 / 0.76)
    plain = damage.evaluate(g, damage.add_up([eff(slash=1.0)], stacks=False), enemy=Enemy(None, 0.0))
    assert plain.tau_stacks == 0.0
    # enough status chance caps it at 10
    r = damage.evaluate(
        gun(status_chance=1.0), damage.add_up([eff(tau=1.0)], stacks=False), enemy=Enemy(None, 0.0)
    )
    assert r.tau_stacks == 10.0


def test_brysko_and_kullervo_prime_have_ability_data():
    data = frames.kb_abilities()
    b = frames.load_frame("/Lotus/Powersuits/Brysko/Brysko", data)
    assert [a["ability"] for a in b.abilities] == [
        "Deadman's Hand",
        "Takedown",
        "Blood Gambit",
        "Corecracker",
    ]
    assert (b.health, b.shields, b.armor, b.energy) == (675, 200, 600, 175)
    assert [a["key"] for a in b.abilities if a["channeled"]] == [4]  # Corecracker is an exalted weapon
    k = frames.load_frame("/Lotus/Powersuits/PaxDuviricus/KullervoPrime", data)
    assert [a["ability"] for a in k.abilities][0] == "Wrathful Advance" and k.armor == 625


def test_generator_reads_every_frame_key_form():
    sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
    import ability_scaling

    entry = '\n\t\t{key} = {{\n\t\t\tAbilities = {{ "A", "B" }},\n\t\t\tHealth = 270,\n\t\t\tInternalName = "/P/{n}"\n\t\t}},'
    lua = "".join(
        entry.format(key=k, n=i)
        for i, k in enumerate(["Wisp", '["Wisp Prime"]', "['Gyre Prime'] ", '["Gauss"]'])
    )
    got = ability_scaling.module_frames(lua)
    assert [f["frame"] for f in got] == ["Wisp", "Wisp Prime", "Gyre Prime", "Gauss"]
    assert got[1]["health"] == 270.0
