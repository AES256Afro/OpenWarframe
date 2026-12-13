"""The Easy wins account check and the inventory fields it reads. No network."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import yaml

from openwarframe.account import parse_profile
from openwarframe.guide import easy_wins as ew
from openwarframe.guide.kb import kb_dir
from openwarframe.guide.tau import TAU_QUEST
from openwarframe.inventory import Inventory, load_inventory, parse_inventory
from openwarframe.report import build_report

from .test_tau import _codex

NOW = datetime(2026, 12, 12, 12, tzinfo=UTC)
SHARD = ew.SHARD_PREFIX + "Amar"
GENESIS = "/Lotus/Weapons/Tenno/IncarnonAdapters/BoarIncarnonAdapter"


def test_inventory_reads_quests_founder_focus_and_incarnon_ranks(tmp_path: Path):
    data = {
        "Suits": [],
        "MiscItems": [],
        "QuestKeys": [
            {"ItemType": TAU_QUEST, "Completed": True},
            {"ItemType": "/Lotus/Types/Keys/X", "Progress": [{"c": 1}]},
        ],
        "Founder": 3,
        "FocusXP": {"AP_DEFENSE": 1810569, "AP_WARD": 0},
        "EvolutionProgress": [{"ItemType": "/Lotus/Weapons/Boar", "Rank": 5}],
    }
    inv = parse_inventory(data)
    assert inv.quests == {TAU_QUEST: True, "/Lotus/Types/Keys/X": False}
    assert (inv.founder, inv.focus, inv.evolutions) == (
        3,
        {"AP_DEFENSE": 1810569},
        {"/Lotus/Weapons/Boar": 5},
    )
    # no quest list in the file: unknown, not "none done"
    assert parse_inventory({"Suits": []}).quests is None
    # a saved file is dated by when it was saved, so an old file reads as old
    f = tmp_path / "inventory.json"
    f.write_text(json.dumps(data), encoding="utf-8")
    old = datetime(2026, 12, 6, 21, 58, tzinfo=UTC).timestamp()
    os.utime(f, (old, old))
    assert load_inventory(f).loaded_at == datetime(2026, 12, 6, 21, 58, tzinfo=UTC)


def _report(cx, **extra):
    profile = {
        "Results": [{"DisplayName": "Tester", "PlayerLevel": 24, "Missions": [], **extra}],
        "Stats": {},
    }
    return build_report(parse_profile(profile, codex=cx, taken_at=NOW), cx)


def _inventory() -> Inventory:
    inv = Inventory(loaded_at=NOW, source="x", regal_aya=30)
    inv.pending = [
        {"recipe": "/Lotus/Types/Recipes/Done", "ready_at": "2026-12-11T00:00:00+00:00"},
        {"recipe": "/Lotus/Types/Recipes/Later", "ready_at": "2026-12-13T00:00:00+00:00"},
    ]
    inv.misc = {ew.CATALYST: 2, SHARD: 3, GENESIS: 1, "/Lotus/Upgrades/Focus/PowerLens": 4}
    inv.focus = {"AP_DEFENSE": 200_000}
    inv.founder = 3
    inv.quests = {}
    return inv


def test_wins_from_inventory(tmp_path: Path):
    cx = _codex(tmp_path)
    out = ew.build_wins(_report(cx), cx, _inventory(), kb_dir(), now=NOW)
    wins = {w["id"]: w for w in out["wins"]}
    assert [i["name"] for i in wins["foundry"]["items"]] == [cx.display_name("/Lotus/Types/Recipes/Done")]
    install = {i["name"]: i["note"] for i in wins["install"]["items"]}
    assert install["Focus Lenses"].startswith("4 x")
    assert any(n.startswith("2 x") for n in install.values())
    assert "fuse into a Tauforged" in wins["archon_shards"]["detail"]
    assert wins["incarnon"]["items"][0]["note"].startswith("1 x, you don't own")
    assert wins["focus"]["items"] == [{"name": "Vazarin", "note": "200,000"}]
    assert wins["helminth"]["effort"] == "longer"  # no Helminth data in the file
    assert wins["founder"]["done"] is False and wins["founder"]["items"][0]["note"] == "not leveled"
    assert "currency_Regal Aya" in wins
    weekly = {i["name"]: i for i in wins["weekly"]["items"]}
    assert weekly["Helminth Invigorations"]["open"] is False
    # cheapest first; finished cards last
    efforts = [ew.EFFORT_ORDER[w["effort"]] for w in out["wins"] if not w.get("done")]
    assert efforts == sorted(efforts)
    assert out["has_inventory"] and out["inventory_date"] == NOW.isoformat()


def test_wins_without_inventory_use_the_profile_only(tmp_path: Path):
    cx = _codex(tmp_path)
    out = ew.build_wins(_report(cx), cx, None, kb_dir(), now=NOW)
    assert out["available"] and not out["has_inventory"]
    assert not {"foundry", "install", "founder", "weekly"} & {w["id"] for w in out["wins"]}


def test_tau_cards_follow_the_planner():
    turn_in = {"kind": "turn_in", "standing": 4000, "items": [{"name": "Jack", "count": 4, "standing": 4000}]}
    up = {"kind": "rank_up", "rank": 2, "title": "Feature"}
    tau = {
        "available": True,
        "quest_done": True,
        "syndicates": [
            {
                "tag": "TauFornaxSyndicate",
                "name": "Fornax Alliance",
                "plan": {"steps": [turn_in, up], "keep": [{"name": "Ace", "held": 2, "need": 5}]},
            },
            {"tag": "HighMoonSyndicate", "name": "Cleaving Glaive", "plan": {"steps": []}},
            {"tag": "Other", "name": "Other", "plan": None},
        ],
    }
    [card] = ew.tau_wins(tau)
    assert card["id"] == "tau_turnin_TauFornaxSyndicate"
    assert card["title"] == "Turn in 4,000 Fornax Alliance standing and rank up to Feature"
    assert [i["name"] for i in card["items"]] == ["Turn in 4 x Jack", "Rank up to Feature", "Keep 2 x Ace"]
    tau["syndicates"][0]["plan"]["steps"] = [up]
    assert ew.tau_wins(tau)[0]["title"] == "Rank up Fornax Alliance to Feature"
    assert [w["id"] for w in ew.tau_wins({"available": True, "quest_done": False})] == ["tau_quest"]
    assert ew.tau_wins({"available": False}) == []


def test_capped_syndicates_skip_tiny_ladders_and_nightwave():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE syndicate (tag TEXT, data TEXT)")
    ladder = [{"level": 1, "maxStanding": 27000}, {"level": 2, "maxStanding": 71000}]
    tiny = [{"level": 2, "maxStanding": 2}, {"level": 3, "maxStanding": 3}]
    conn.executemany(
        "INSERT INTO syndicate VALUES (?, ?)",
        [
            ("NecraloidSyndicate", json.dumps({"titles": ladder})),
            ("KahlSyndicate", json.dumps({"titles": tiny})),
            ("RadioLegion9Syndicate", json.dumps({"titles": ladder})),
        ],
    )
    syn = SimpleNamespace
    report = SimpleNamespace(
        syndicates=[
            syn(tag="NecraloidSyndicate", name="Necraloid", rank=1, standing=27000),
            syn(tag="KahlSyndicate", name="Kahl's Garrison", rank=2, standing=2),
            syn(tag="RadioLegion9Syndicate", name="Nightwave", rank=1, standing=27000),
        ]
    )
    w = ew.syndicate_capped_win(report, SimpleNamespace(conn=conn))
    assert [i["name"] for i in w["items"]] == ["Necraloid"]


def test_account_knowledge_files_are_well_formed():
    root = kb_dir() / "account"
    quests = yaml.safe_load((root / "quests.yaml").read_text(encoding="utf-8"))
    assert quests["last_verified"] and quests["sources"]
    for name, q in quests["quests"].items():
        assert isinstance(name, str) and isinstance(q, dict), name
        assert set(q) <= {"reward", "unlocks", "starts"}, name
    wins = yaml.safe_load((root / "wins.yaml").read_text(encoding="utf-8"))
    for c in wins["currencies"]:
        assert c["item"] and c["text"]
    for t in wins["weekly"]:
        assert t["name"] and t["text"]
