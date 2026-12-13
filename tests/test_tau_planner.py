"""The Tau loot planner: DE's Fornax bounty table, syndicate rank math, the ranked reward
pools, and the Tau page wiring. No network."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import yaml

from openwarframe.account import parse_profile
from openwarframe.app.data import build_app_data
from openwarframe.app.server import page_source
from openwarframe.codex import Codex, CodexPayloads, build_codex
from openwarframe.guide import tau as tau_mod
from openwarframe.guide.kb import kb_dir
from openwarframe.inventory import Inventory
from openwarframe.report import build_report
from openwarframe.sources.static import de_droptables

from .test_codex_build import CELL, CHASSIS_BP, _drops, _pe, _plus

# shaped like DE's page: a double space in the level, no rotation headers, one stage row
DE_PAGE = """<html><body><p><b>Last Update:</b>
10 December, 2026
<h3 id="otherRewards">Other:</h3><table><tr><th colspan="3">Not this one</th></tr></table>
<h3 id="tauRewards">Tau Fornax Bounty Rewards:</h3>
<table><tr><th colspan="3">Level  55 - 60 Tau Fornax Casino Bounty</th></tr>
<tr><td class="pad-cell"></td><th colspan="2">Final stage</th></tr>
<tr><td></td><td>Orokin Cell</td><td>Uncommon (20.00%)</td></tr>
<tr><td></td><td>50000X Chips</td><td>Uncommon (13.16%)</td></tr>
<tr class="blank-row"><td class="blank-row" colspan="3"></td></tr>
<tr><th colspan="3">Level  65 - 70 Tau Fornax Docks Bounty</th></tr>
<tr><td class="pad-cell"></td><th colspan="2">Final stage</th></tr>
<tr><td></td><td>Rhino Prime Chassis Blueprint</td><td>Rare (5.26%)</td></tr>
</table></body></html>"""


def test_de_droptables_reads_the_fornax_bounties():
    table = de_droptables.section_html(DE_PAGE, "tauRewards")
    bounties = de_droptables.parse_bounties(table)
    assert [b["bountyLevel"] for b in bounties] == [
        "Level 55 - 60 Tau Fornax Casino Bounty",
        "Level 65 - 70 Tau Fornax Docks Bounty",
    ]
    assert bounties[0]["rewards"]["C"] == [
        {"itemName": "Orokin Cell", "rarity": "Uncommon", "chance": 20.0, "stage": "Final stage"},
        {"itemName": "50000X Chips", "rarity": "Uncommon", "chance": 13.16, "stage": "Final stage"},
    ]
    assert de_droptables.page_date(DE_PAGE) == "10 December, 2026"
    assert de_droptables.section_html(DE_PAGE, "nope") is None


class _Client:
    def __init__(self, page: str | Exception) -> None:
        self.page = page

    def get(self, url: str, **_):
        if isinstance(self.page, Exception):
            raise self.page
        return self.page.encode()


def test_de_supplement_only_fills_what_wfcd_lacks():
    wfcd: dict = {"cetusBountyRewards": [{"bountyLevel": "Level 5 - 15 Cetus Bounty"}]}
    assert de_droptables.supplement(_Client(DE_PAGE), wfcd) == "10 December, 2026"
    assert len(wfcd["tauRewards"]) == 2
    # once WFCD carries the table, DE's page is not read at all
    assert de_droptables.missing_sections(wfcd) == []
    assert de_droptables.supplement(_Client(OSError("must not be called")), wfcd) is None
    # a failure leaves the data as it was
    bare: dict = {}
    assert de_droptables.supplement(_Client(OSError("offline")), bare) is None
    assert bare == {}


def _codex(tmp_path: Path) -> Codex:
    drops = _drops()
    drops.data["tauRewards"] = de_droptables.parse_bounties(de_droptables.section_html(DE_PAGE, "tauRewards"))
    drops.data["enemyModTables"].append(
        {
            "enemyName": "Sump Captor",
            "enemyModDropChance": "3.00",
            "mods": [{"modName": "Orokin Cell", "rarity": "Rare", "chance": 14.29}],
        }
    )
    path = tmp_path / "codex.sqlite"
    conn = sqlite3.connect(path)
    build_codex(conn, CodexPayloads(public_export=_pe(), plus=_plus(), drops=drops, market=[]))
    conn.close()
    return Codex(path)


def test_codex_files_fornax_bounties_under_fornax(tmp_path: Path):
    cx = _codex(tmp_path)
    rows = [
        tuple(r)
        for r in cx.conn.execute(
            "SELECT bounty, rotation, stage, item, chance FROM bounty_reward WHERE region = 'Fornax'"
        )
    ]
    assert ("Level 55 - 60 Tau Fornax Casino Bounty", "C", "Final stage", CELL, 20.0) in rows
    assert ("Level 65 - 70 Tau Fornax Docks Bounty", "C", "Final stage", CHASSIS_BP, 5.26) in rows


def test_pools_rank_by_what_you_need_and_skip_ignored(tmp_path: Path):
    cx = _codex(tmp_path)
    acts = tau_mod.build_activities(cx, {CELL}, {CELL}, set(), {"Sump ": "Perita"})
    bounty = next(r for r in acts["runs"] if "Casino" in r["place"])
    assert (bounty["score"], bounty["best_rotation"], bounty["needs"]) == (
        20.0,
        "Final stage",
        ["Orokin Cell"],
    )
    sump = next(e for e in acts["enemies"] if e["place"] == "Sump Captor")
    # 3% mod roll times 14.29% for this mod
    assert sump["score"] == round(14.29 * 3 / 100, 3) and sump["mission"] == "Perita"
    # an ignored item still shows in the table but does not score
    acts = tau_mod.build_activities(cx, {CELL}, {CELL}, {CELL}, {})
    bounty = next(r for r in acts["runs"] if "Casino" in r["place"])
    assert bounty["score"] == 0 and bounty["needs"] == []
    assert any(d["name"] == "Orokin Cell" for r in bounty["rotations"] for d in r["drops"])


def test_bounty_names_read_as_hubs():
    hubs = {"Casino": "Lastbloom Lounge", "Docks": "Manifold 90-BF"}
    data = {
        "a": ["Level 55 - 60 Tau Fornax Casino Bounty: Final stage"],
        "b": "Level 65 - 70 Tau Fornax Docks Bounty",
    }
    assert tau_mod._hub_names(data, hubs) == {
        "a": ["Lastbloom Lounge bounty, level 55-60: Final stage"],
        "b": "Manifold 90-BF bounty, level 65-70",
    }


KB = {
    "syndicates": [
        {
            "tag": "TauFornaxSyndicate",
            "name": "Fornax Alliance",
            "daily_key": "Taufornax",
            "standing_items": [{"item": CELL, "standing": 1000}],
            "ranks": [
                {"rank": 0, "title": "Neutral", "max": 5000},
                {"rank": 1, "title": "Curiosity", "standing": 5000, "max": 22000},
                {
                    "rank": 2,
                    "title": "Feature",
                    "standing": 22000,
                    "max": 44000,
                    "credits": 25000,
                    "sacrifice": [{"item": CELL, "count": 2}],
                },
                {"rank": 3, "title": "Headliner", "standing": 44000, "max": 70000},
            ],
        }
    ]
}


def _report(cx: Codex, standing: int, rank: int):
    profile = {
        "Results": [
            {
                "DisplayName": "Tester",
                "PlayerLevel": 24,
                "Missions": [],
                "Affiliations": [{"Tag": "TauFornaxSyndicate", "Standing": standing, "Title": rank}],
            }
        ],
        "Stats": {},
    }
    return build_report(parse_profile(profile, codex=cx, taken_at=datetime(2026, 12, 12, tzinfo=UTC)), cx)


def _inv(**misc: int) -> Inventory:
    inv = Inventory(loaded_at=datetime(2026, 12, 12, tzinfo=UTC), source="x", credits=30000)
    inv.misc.update(misc)
    return inv


def test_syndicate_standing_is_a_running_total(tmp_path: Path):
    cx = _codex(tmp_path)
    # rank 1 starts at 5,000; rank 2 needs 22,000 more, so it starts at 27,000
    [s] = tau_mod.build_syndicates(_report(cx, 5000, 1), _inv(), cx, KB, {"Taufornax": 28000})
    assert (s["in_rank"], s["rank_width"], s["daily_left"], s["daily_cap"]) == (0, 22000, 28000, 28000)
    n = s["next"]
    assert (n["rank"], n["standing_short"], n["days"], n["ready"]) == (2, 22000, 1, False)
    assert n["sacrifice"][0]["short"] == 2 and n["sacrifice"][0]["buy"] == []
    # a kb vendor for a sacrifice item is offered next to the drop
    sold = {**KB, "vendors": [{"item": CELL, "vendor": "Garvon (Lastbloom Lounge)", "cost": "5,000 Chips"}]}
    [s] = tau_mod.build_syndicates(_report(cx, 5000, 1), _inv(), cx, sold)
    assert s["next"]["sacrifice"][0]["buy"] == ["Garvon (Lastbloom Lounge): 5,000 Chips"]
    # standing full and the sacrifice held: ready, and the cards in hand are counted
    [s] = tau_mod.build_syndicates(_report(cx, 27000, 1), _inv(**{CELL: 3}), cx, KB)
    assert s["next"]["ready"] and s["next"]["standing_short"] == 0
    assert s["in_hand_total"] == 3000
    # not enough credits: not ready
    poor = _inv(**{CELL: 3})
    poor.credits = 100
    [s] = tau_mod.build_syndicates(_report(cx, 27000, 1), poor, cx, KB)
    assert not s["next"]["ready"]
    # the top rank holds its own maximum
    [s] = tau_mod.build_syndicates(_report(cx, 71000, 3), None, cx, KB)
    assert s["next"] is None and (s["in_rank"], s["rank_width"]) == (0, 70000)


class _Names:
    def name_of(self, unique_name: str) -> str:
        return unique_name.rsplit("/", 1)[-1]


def _real_syndicate(tag: str) -> tuple[dict, dict[int, dict]]:
    kb = yaml.safe_load((kb_dir() / "tau" / "tau.yaml").read_text(encoding="utf-8"))
    syn = next(s for s in kb["syndicates"] if s["tag"] == tag)
    return syn, {r["rank"]: r for r in syn["ranks"]}


FORNAX = "/Lotus/Types/Gameplay/TauFornax/Resources/"
GLAIVE = "/Lotus/Types/Gameplay/TauHighMoon/Pickups/"


def _cards(**counts: int) -> Inventory:
    inv = Inventory(loaded_at=datetime(2026, 12, 12, tzinfo=UTC), source="x", credits=150000)
    inv.misc.update({FORNAX + k: v for k, v in counts.items()})
    return inv


def _plan(syn, ranks, rank: int, standing: int, inv: Inventory, left: int | None) -> dict:
    floor = sum(int(ranks[k]["standing"]) for k in range(1, rank + 1))
    return tau_mod.turn_in_plan(syn, rank, standing, floor, inv, _Names(), left, ranks)


def test_turn_ins_stop_at_the_rank_cap_then_rank_up_and_keep_later_sacrifices():
    syn, ranks = _real_syndicate("TauFornaxSyndicate")
    inv = _cards(
        TauFornaxDogTagJoker=3,
        TauFornaxDogTagJack=9,
        TauFornaxDogTagQueen=1,
        TauFornaxDogTagKing=5,
        TauFornaxDogTagAce=2,
        TauFornaxResourceLastbloomSignet=377,
        TauFornaxResourceChips=366500,
    )
    # rank 1 runs from 5,000 to 27,000, so 4,000 fits before the rank-up
    plan = _plan(syn, ranks, 1, 23000, inv, 23500)
    first, up, second = plan["steps"]
    assert first["standing"] == 4000 and up == {"kind": "rank_up", "rank": 2, "title": "Feature"}
    # the rank 2 sacrifice (2 Jacks) and the Queens, Kings and Aces ranks 3 to 5 ask for stay
    assert second["standing"] == 6500
    used: dict[str, int] = {}
    for st in (first, second):
        for x in st["items"]:
            used[x["name"]] = used.get(x["name"], 0) + x["count"]
    assert used == {"TauFornaxDogTagJoker": 3, "TauFornaxDogTagJack": 7, "TauFornaxDogTagKing": 1}
    assert plan["spare_total"] == 10500
    keep = {k["name"]: (k["held"], k["need"], k["ranks"]) for k in plan["keep"]}
    assert keep["TauFornaxDogTagJack"] == (9, 2, [2])
    assert keep["TauFornaxDogTagAce"] == (2, 5, [5])


def test_tomorrow_cover_runs_the_plan_with_a_fresh_daily_limit():
    syn, ranks = _real_syndicate("TauFornaxSyndicate")
    held = dict(
        TauFornaxDogTagJoker=3,
        TauFornaxDogTagJack=4,
        TauFornaxDogTagQueen=5,
        TauFornaxDogTagKing=4,
        TauFornaxResourceHydraulysticFluid=160,
        TauFornaxResourceChips=436500,
    )
    floor = 5000 + 22000

    def cover(aces: int) -> dict:
        inv = _cards(**held, TauFornaxDogTagAce=aces)
        return tau_mod.tomorrow_cover(syn, 2, 46500, floor, inv, _Names(), 28000, ranks)

    # spare: 3 Jokers, 4 Jacks, 2 Queens, 2 Aces; rank 3's sacrifice is held, so all 28,000 fits
    assert cover(7) == {"cover": 14500, "fits": 28000, "rank_up": None}
    # four more Aces reach rank 3 (24,500 away) and go on into it
    assert cover(11) == {"cover": 26500, "fits": 28000, "rank_up": 3}
    # without the sacrifice, only the 24,500 up to the rank cap fits
    held["TauFornaxResourceHydraulysticFluid"] = 0
    assert cover(7)["fits"] == 24500


def test_no_rank_up_without_the_sacrifice_or_past_the_daily_limit():
    syn, ranks = _real_syndicate("TauFornaxSyndicate")
    inv = _cards(TauFornaxDogTagJoker=3, TauFornaxDogTagJack=9, TauFornaxResourceChips=366500)
    # no Lastbloom Signets: fill the rank, stop there
    plan = _plan(syn, ranks, 1, 23000, inv, 23500)
    assert [st["kind"] for st in plan["steps"]] == ["turn_in"] and plan["steps"][0]["standing"] == 4000
    # 2,500 left today: an exact fill with a Joker, and still no rank-up
    plan = _plan(syn, ranks, 1, 23000, inv, 2500)
    assert [(st["kind"], st["standing"]) for st in plan["steps"]] == [("turn_in", 2500)]
    # nothing spare: no steps at all
    assert _plan(syn, ranks, 1, 23000, _cards(TauFornaxDogTagJack=2), 23500)["steps"] == []


def test_specimens_shared_by_two_items_are_kept_once():
    syn, ranks = _real_syndicate("HighMoonSyndicate")
    inv = Inventory(loaded_at=datetime(2026, 12, 12, tzinfo=UTC), source="x", credits=150000)
    inv.misc.update(
        {
            GLAIVE + "HMSyndicateMedallionA": 2,
            GLAIVE + "HMSyndicateMedallionBase": 1,
            GLAIVE + "HMSyndicateMedallionB": 4,
            GLAIVE + "HMSyndicateMedallionC": 5,
            GLAIVE + "HMSyndicateMedallionD": 2,
            GLAIVE + "HMSyndicateMedallionE": 2,
        }
    )
    plan = _plan(syn, ranks, 2, 27000, inv, 28000)
    # ranks 3 to 5 ask for one A-or-Base, 3 B, 2 C, 4 D and 3 E
    [step] = plan["steps"]
    assert step["standing"] == plan["spare_total"] == 2 * 500 + 1000 + 3 * 2000
    keep = {k["name"]: (k["held"], k["need"]) for k in plan["keep"]}
    assert keep["HMSyndicateMedallionA"] == (3, 1)
    assert keep["HMSyndicateMedallionD"] == (2, 4)


def test_later_rank_ups_count_what_is_left_after_the_next_one():
    syn, _ranks = _real_syndicate("TauFornaxSyndicate")
    inv = _cards(TauFornaxDogTagQueen=1, TauFornaxDogTagAce=2, TauFornaxResourceChips=351000)
    later = {x["ids"][0].rsplit("/", 1)[-1]: x for x in tau_mod.later_needs(syn, 2, inv)}
    # every King went in: rank 4 asks for 4; rank 5 asks for 5 Aces and you hold 2
    assert (later["TauFornaxDogTagKing"]["short"], later["TauFornaxDogTagKing"]["ranks"]) == (4, [4])
    assert (later["TauFornaxDogTagAce"]["short"], later["TauFornaxDogTagAce"]["have"]) == (3, 2)
    # Queens are the next rank's (shown there); Chips cover ranks 4 and 5 after rank 3 takes 30,000
    assert "TauFornaxDogTagQueen" not in later and "TauFornaxResourceChips" not in later
    assert tau_mod.later_needs(syn, 2, None) == []
    glaive, _ = _real_syndicate("HighMoonSyndicate")
    inv = Inventory(loaded_at=datetime(2026, 12, 12, tzinfo=UTC), source="x", credits=0)
    inv.misc[GLAIVE + "HMSyndicateMedallionD"] = 2
    d = next(x for x in tau_mod.later_needs(glaive, 2, inv) if x["ids"] == [GLAIVE + "HMSyndicateMedallionD"])
    # rank 3 takes one of the two; ranks 4 and 5 ask for 3 more
    assert (d["have"], d["need"], d["short"], d["ranks"]) == (1, 3, 2, [4, 5])


def test_quest_done_from_profile_or_inventory(tmp_path: Path):
    cx = _codex(tmp_path)
    joined = _report(cx, 5000, 1)
    assert tau_mod.quest_done(joined, None) is True
    fresh = build_report(
        parse_profile(
            {"Results": [{"DisplayName": "T", "PlayerLevel": 1, "Missions": []}], "Stats": {}},
            codex=cx,
            taken_at=datetime(2026, 12, 12, tzinfo=UTC),
        ),
        cx,
    )
    assert tau_mod.quest_done(fresh, None) is None
    inv = _inv()
    inv.quests = {}
    assert tau_mod.quest_done(fresh, inv) is False
    inv.quests = {tau_mod.TAU_QUEST: True}
    assert tau_mod.quest_done(fresh, inv) is True
    # an inventory saved before Tau, with a profile that has played it
    inv.quests = {}
    assert tau_mod._inventory_before_tau(inv, joined) is True


def test_tau_knowledge_file_is_well_formed():
    kb = yaml.safe_load((kb_dir() / "tau" / "tau.yaml").read_text(encoding="utf-8"))
    assert kb["last_verified"] and kb["sources"]
    for g in kb["groups"]:
        assert g["id"] and g["title"] and g["items"]
        assert all(tau_mod._ids(x) for x in g["items"])
    for syn in kb["syndicates"]:
        ranks = [r["rank"] for r in syn["ranks"]]
        assert ranks == list(range(len(ranks)))
        for r in syn["ranks"][1:]:
            assert isinstance(r["standing"], int) and isinstance(r["max"], int)
            for s in r.get("sacrifice", []):
                assert tau_mod._ids(s["item"]) and s["count"] > 0
    assert {a["source"] for a in kb["advice"]} <= {"official", "community"}
    assert all(v.get("vendor") and v.get("item") for v in kb["vendors"])


def test_app_data_carries_both_guides(tmp_path: Path):
    cx = _codex(tmp_path)
    d = build_app_data(_report(cx, 5000, 1), cx, None, daily_left={"Taufornax": 1000})
    assert d["tau"]["available"] and d["tau"]["quest_done"] is True
    fornax = next(s for s in d["tau"]["syndicates"] if s["tag"] == "TauFornaxSyndicate")
    assert fornax["daily_left"] == 1000
    assert d["wins"]["available"] and d["wins"]["has_inventory"] is False
    goals = d["tau"]["goals"]
    assert [g["id"] for g in goals["goals"]][:2] == ["tonight", "TauFornaxSyndicate"]
    assert goals["status"][0]["left"] == 1000


def test_tau_and_wins_pages_are_wired_in():
    page = page_source()
    for name in ("function renderTau()", "function renderWins()", 'id:"tau"', 'id:"wins"'):
        assert name in page
    assert 'kind:"tau"' in page  # market prices for Tau items
    assert 'VIEW==="tau"' in page and 'VIEW==="wins"' in page
    assert "function tauGoals(t)" in page and 'id="tau-goals"' in page
