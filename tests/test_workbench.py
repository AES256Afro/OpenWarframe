"""Build workbench: polarity and capacity, goals and their weights, hand-placed builds, ranking a
slot, filling a build, saved builds, sharing as text and the /api/workbench routes. Synthetic game
data only; nothing here touches the network."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from itertools import combinations
from pathlib import Path

import pytest

from openwarframe.builds import frames as fr
from openwarframe.builds import workbench as wb

SARYN = "/Lotus/Powersuits/Saryn/SarynPrime"  # in kb/builds/abilities.json


def _db(path: Path) -> sqlite3.Connection:
    from openwarframe.codex.schema import SCHEMA

    con = sqlite3.connect(path)
    con.executescript(SCHEMA)

    def add(
        uid,
        name,
        lines,
        *,
        drain=4,
        rank=0,
        kind="WARFRAME",
        compat="WARFRAME",
        pol="AP_ATTACK",
        utility=False,
    ):
        d = {"type": kind, "compatName": compat, "baseDrain": drain, "fusionLimit": rank, "polarity": pol,
             "isUtility": utility, "rarity": "RARE", "levelStats": [{"stats": lines}] * (rank + 1)}  # fmt: skip
        con.execute(
            "INSERT INTO item VALUES (?,?,?,?,?,?,?,?)",
            (uid, name, "Mod", None, None, None, None, json.dumps(d)),
        )

    add("/M/Intensify", "Intensify", ["+30% Ability Strength"], drain=6, rank=5)
    add("/M/UmbralIntensify", "Umbral Intensify", ["+44% Ability Strength"], drain=6, rank=5, pol="AP_UMBRA")
    add("/M/Continuity", "Continuity", ["+30% Ability Duration"], drain=4, rank=5)
    add("/M/Stretch", "Stretch", ["+45% Ability Range"], drain=4, rank=5, pol="AP_TACTIC")
    add("/M/Streamline", "Streamline", ["+30% Ability Efficiency"], drain=4, rank=5, pol="AP_TACTIC")
    add("/M/Vitality", "Vitality", ["+440% Health"], drain=2, rank=10, pol="AP_DEFENSE")
    add("/M/SteelFiber", "Steel Fiber", ["+100% Armor"], drain=4, rank=10, pol="AP_DEFENSE")
    add("/M/BlindRage", "Blind Rage", ["+99% Ability Strength", "-55% Ability Efficiency"], drain=6, rank=10)
    add(
        "/M/Adaptation",
        "Adaptation",
        ["When Damaged:", "+10% Resistance for 20s. Stacks up to 90%."],
        rank=10,
    )
    add("/M/Drift", "Cunning Drift", ["+15% Ability Range"], drain=2, rank=5, pol="AP_TACTIC", utility=True)
    add(
        "/A/Physique",
        "Physique",
        ["Squad gains +20% Maximum Health"],
        drain=-2,
        rank=5,
        kind="AURA",
        compat="AURA",
        pol="AP_DEFENSE",
    )
    add(
        "/A/Projection",
        "Corrosive Projection",
        ["Enemies lose -18% Armor"],
        drain=-2,
        rank=5,
        kind="AURA",
        compat="AURA",
        pol="AP_ATTACK",
    )
    add(
        "/M/Aug",
        "Venom Dose",
        ["Toxic Lash Augment: Allies gain Corrosive damage."],
        drain=6,
        rank=3,
        compat="Saryn",
    )
    arc = {"levelStats": [{"stats": ["On Kill:", "+0.24% Ability Strength. Stacks up to 250x."]}] * 6}
    con.execute(
        "INSERT INTO item VALUES (?,?,?,?,?,?,?,?)",
        ("/Arc/Molt", "Molt Augmented", "Arcane", None, None, None, None, json.dumps(arc)),
    )
    # a gun with four elemental mods (their order decides what combines)
    gun = {"name": "Testgun", "productCategory": "LongGuns", "damagePerShot": [30, 40, 30] + [0] * 17,
           "criticalChance": 0.2, "criticalMultiplier": 2, "procChance": 0.3, "fireRate": 10,
           "multishot": 1, "magazineSize": 30, "reloadTime": 2, "trigger": "AUTO"}  # fmt: skip
    con.execute(
        "INSERT INTO item VALUES (?,?,?,?,?,?,?,?)",
        ("/G", "Testgun", "Primary", "LongGuns", 0, None, None, json.dumps(gun)),
    )
    con.execute("INSERT INTO weapon_class VALUES ('/G', 'RIFLE', NULL, '[]')")

    def gmod(uid, name, line, drain=4, rank=5, pol="AP_ATTACK", utility=False):
        d = {"type": "PRIMARY", "compatName": "Rifle", "baseDrain": drain, "fusionLimit": rank, "polarity": pol,
             "rarity": "RARE", "isUtility": utility, "levelStats": [{"stats": [line]}] * (rank + 1)}  # fmt: skip
        con.execute(
            "INSERT INTO item VALUES (?,?,?,?,?,?,?,?)",
            (uid, name, "Mod", None, None, None, None, json.dumps(d)),
        )

    gmod("/GM/Serration", "Serration", "+165% Damage", drain=4, rank=10)
    gmod("/GM/Split", "Split Chamber", "+90% Multishot", drain=15, pol="AP_TACTIC")
    gmod("/GM/Heat", "Hellfire", "+90% <DT_FIRE_COLOR>Heat", pol="AP_TACTIC")
    gmod("/GM/Cold", "Cryo Rounds", "+90% <DT_FREEZE_COLOR>Cold", pol="AP_DEFENSE")
    gmod("/GM/Toxin", "Infected Clip", "+90% <DT_POISON_COLOR>Toxin", pol="AP_TACTIC")
    gmod("/GM/Elec", "Stormbringer", "+90% <DT_ELECTRICITY_COLOR>Electricity", pol="AP_DEFENSE")
    gmod("/GM/Recoil", "Steady Hands", "-60% Weapon Recoil", drain=2, pol="AP_DEFENSE", utility=True)
    con.commit()
    return con


@pytest.fixture
def con(tmp_path: Path) -> sqlite3.Connection:
    return _db(tmp_path / "codex.sqlite")


def spec(**slots) -> dict:
    """{"s1": ("/M/x", rank, pol), "aura": ..., "exilus": ...} -> a frame spec."""
    s = wb.clean_spec("frame", {})
    for k, v in slots.items():
        target = s[k] if k in ("aura", "exilus") else s["slots"][int(k[1:]) - 1]
        target.update(id=v[0], rank=v[1], pol=v[2] if len(v) > 2 else "")
    return s


# -- polarity and capacity (wiki Polarity, Aura) -------------------------------------------------


def test_slot_drain_follows_polarity():
    assert wb.slot_drain(11, "AP_ATTACK", "") == 11  # unpolarized: as listed
    assert wb.slot_drain(11, "AP_ATTACK", "AP_ATTACK") == 6  # matching: half, rounded up
    assert wb.slot_drain(11, "AP_ATTACK", "AP_DEFENSE") == 14  # other polarity: +25%, rounded up
    assert wb.slot_drain(10, "AP_ATTACK", "AP_DEFENSE") == 13
    assert wb.slot_drain(9, "AP_UNIVERSAL", "AP_DEFENSE") == 9  # no polarity on the mod: as listed
    assert wb.slot_drain(0, "AP_ATTACK", "AP_DEFENSE") == 0


def test_aura_bonus_follows_polarity():
    assert wb.aura_bonus(-7, "AP_DEFENSE", "AP_DEFENSE") == 14
    assert wb.aura_bonus(-7, "AP_DEFENSE", "") == 7
    assert wb.aura_bonus(-9, "AP_DEFENSE", "AP_ATTACK") == 7  # 80%, rounded down
    assert wb.aura_bonus(-5, "AP_DEFENSE", "AP_ANY") == 10  # Aura Forma takes any aura


# -- goals ---------------------------------------------------------------------------------------


def test_goal_weights_multiply_the_ability_weights():
    frame = fr.load_frame(SARYN)
    base = fr.weights_for(frame, None, "some")
    w = wb.goal_weights(frame, None, wb.GOALS["sp_survival"], "squad")
    assert w.efficiency == pytest.approx(base.efficiency * 1.5)
    assert w.survivability == pytest.approx(2.5) and w.strength == pytest.approx(base.strength)
    solo = wb.goal_weights(frame, None, wb.GOALS["sp_survival"], "solo")
    assert solo.survivability == pytest.approx(2.5 * 1.5) and solo.efficiency == pytest.approx(
        base.efficiency * 1.5 * 1.25
    )
    assert wb.goal_weights(frame, None, wb.GOALS["fast_clear"], "squad").range == pytest.approx(
        base.range * 1.5
    )
    assert wb.goal_of("nonsense").key == "balanced"
    for g in wb.goals_payload():  # every goal says what it can't judge
        assert g["not_judged"] and g["summary"] and g["level"] in ("sp", "normal", "none")


# -- Warframes -----------------------------------------------------------------------------------


def test_frame_eval_matches_the_frame_model(con):
    cat = wb.frame_catalog(con, SARYN)
    assert {"Adaptation", "Venom Dose", "Physique"} <= {m.name for m in cat.mods.values()}
    s = spec(
        s1=("/M/Intensify", 5, "AP_ATTACK"), s2=("/M/Vitality", 10), aura=("/A/Physique", 5, "AP_DEFENSE")
    )
    e = wb.evaluate_frame(cat, s, goal="balanced")
    frame = cat.frame
    mods = [(cat.mods["/M/Intensify"], 5), (cat.mods["/M/Vitality"], 10), (cat.mods["/A/Physique"], 5)]
    w = wb.goal_weights(frame, None, wb.GOALS["balanced"], "squad")
    assert e["score"] == pytest.approx(
        100 * fr.score(frame, w, mods, fr.totals(frame, [])["effective_health"])
    )
    assert e["stats"]["strength"] == pytest.approx(1.3)
    assert e["stats"]["health"] == pytest.approx(frame.health * (1 + 4.4 + 0.2))
    # capacity: 60 + 14 (aura, matching); Intensify 11 -> 6 matching; Vitality 12 as listed
    assert e["capacity"]["total"] == 74 and e["capacity"]["used"] == 6 + 12
    assert sum(e["terms"].values()) == pytest.approx(e["score"])
    assert not e["issues"]


def test_frame_eval_flags_what_the_game_wont_allow(con):
    cat = wb.frame_catalog(con, SARYN)
    s = spec(
        s1=("/M/Intensify", 5),
        s2=("/M/UmbralIntensify", 5),  # a variant of Intensify
        s3=("/A/Physique", 5),  # an aura in a general slot
        exilus=("/M/Continuity", 5),  # not exilus-capable
    )
    e = wb.evaluate_frame(cat, s)
    rows = {r["slot"]: r for r in e["slots"]}
    assert (
        rows["1"]["counted"]
        and not rows["2"]["counted"]
        and not rows["3"]["counted"]
        and not rows["exilus"]["counted"]
    )
    assert e["stats"]["strength"] == pytest.approx(1.3)  # only Intensify counts
    text = " ".join(e["issues"])
    assert "variants of one mod" in text and "aura slot" in text and "Exilus" in text


def test_frame_eval_says_how_to_fit_capacity(con):
    cat = wb.frame_catalog(con, SARYN)
    heavy = {f"s{i + 1}": (uid, r) for i, (uid, r) in enumerate([
        ("/M/Intensify", 5), ("/M/Continuity", 5), ("/M/Stretch", 5), ("/M/Streamline", 5),
        ("/M/Vitality", 10), ("/M/SteelFiber", 10), ("/M/BlindRage", 10), ("/M/Adaptation", 10)])}  # fmt: skip
    s = spec(**heavy)
    s["reactor"] = False  # 30 capacity: 94 drain can't fit even with every slot polarized
    e = wb.evaluate_frame(cat, s)
    assert e["capacity"]["total"] == 30 and e["capacity"]["forma"] == []
    assert any("even with every slot polarized" in x for x in e["issues"])
    s["reactor"] = True
    e = wb.evaluate_frame(cat, s)
    assert e["capacity"]["total"] == 60 and e["capacity"]["left"] < 0
    hint = e["capacity"]["forma"]
    assert hint and any("Over capacity" in x for x in e["issues"])
    saved = sum(o["saves"] for o in hint)
    assert e["capacity"]["left"] + saved >= 0  # the hint is enough
    assert hint == sorted(hint, key=lambda o: -o["saves"])  # biggest savings first
    for o in hint:  # applying it fits
        s["slots"][int(o["slot"]) - 1]["pol"] = o["polarity"]
    assert wb.evaluate_frame(cat, s)["capacity"]["left"] >= 0


def test_unscored_mods_are_shown_not_counted(con):
    cat = wb.frame_catalog(con, SARYN)
    e = wb.evaluate_frame(cat, spec(s1=("/M/Adaptation", 10), s2=("/M/Aug", 3)))
    rows = {r["slot"]: r for r in e["slots"]}
    assert not rows["1"]["scored"] and "not scored" in rows["1"]["why"]
    assert "Toxic Lash augment" in rows["2"]["why"]
    assert e["score"] == pytest.approx(0.0)


def test_ownership_is_reported(con):
    cat = wb.frame_catalog(con, SARYN)
    e = wb.evaluate_frame(
        cat, spec(s1=("/M/Intensify", 5), s2=("/M/Vitality", 10)), owned={"/M/Intensify": 3}
    )
    assert any("rank 3, not 5" in x for x in e["issues"]) and any(
        "don't have Vitality" in x for x in e["issues"]
    )
    payload = wb.frame_catalog_payload(cat, {"/M/Intensify": 3})
    rows = {m["name"]: m for m in payload["mods"]}
    assert rows["Intensify"]["owned"] == 3 and rows["Vitality"]["owned"] is None
    assert rows["Adaptation"]["counts"] is False and rows["Physique"]["aura"] is True


def test_rank_slot_is_the_best_single_change(con):
    cat = wb.frame_catalog(con, SARYN)
    s = spec(s1=("/M/Intensify", 5), s2=("/M/Streamline", 5))
    r = wb.rank_frame_slot(cat, s, "3", goal="eximus")
    points = [x["points"] for x in r["rows"]]
    assert points == sorted(points, reverse=True)
    names = [x["name"] for x in r["rows"]]
    assert "Umbral Intensify" not in names and "Intensify" not in names  # clashes with slot 1
    assert "Physique" not in names  # auras only in the aura slot
    assert {"Adaptation", "Venom Dose"} <= {u["name"] for u in r["unscored"]}
    # brute force: the top row is the mod that scores best in that slot
    best = None
    for uid in ("/M/Continuity", "/M/Stretch", "/M/Vitality", "/M/SteelFiber", "/M/BlindRage", "/M/Drift"):
        t = json.loads(json.dumps(s))
        t["slots"][2].update(id=uid, rank=cat.mods[uid].max_rank)
        sc = wb.evaluate_frame(cat, t, goal="eximus")["score"]
        best = max(best or (sc, uid), (sc, uid))
    assert r["rows"][0]["id"] == best[1]
    top = r["rows"][0]
    assert "points for eximus" in top["why"] and "weight" in top["why"]
    assert r["headline"].startswith("Best here for eximus") and top["name"] in r["headline"]
    assert wb.rank_frame_slot(cat, s, "12")["error"]


def test_rank_slot_with_only_owned_mods(con):
    cat = wb.frame_catalog(con, SARYN)
    r = wb.rank_frame_slot(cat, spec(), "1", owned={"/M/Continuity": 2}, owned_only=True)
    assert [x["name"] for x in r["rows"]] == ["Continuity"] and r["rows"][0]["rank"] == 2


def test_rank_aura_and_exilus_slots(con):
    cat = wb.frame_catalog(con, SARYN)
    aura = wb.rank_frame_slot(cat, spec(), "aura", goal="sp_survival")
    assert aura["rows"][0]["name"] == "Physique"  # helps your own health
    ex = wb.rank_frame_slot(cat, spec(), "exilus")
    assert [x["name"] for x in ex["rows"]] == ["Cunning Drift"]


def test_goals_change_what_ranks_first(con):
    cat = wb.frame_catalog(con, SARYN)
    s = spec()
    tank = wb.rank_frame_slot(cat, s, "1", goal="sp_survival", team="solo")["rows"][0]["name"]
    clear = wb.rank_frame_slot(cat, s, "1", goal="fast_clear")["rows"][0]["name"]
    assert tank == "Vitality" and clear != "Vitality"


def test_optimize_matches_the_search_and_fits(con):
    cat = wb.frame_catalog(con, SARYN)
    out = wb.optimize_frame(cat, {}, goal="balanced", keep=False)
    e = out["eval"]
    assert e["capacity"]["left"] >= 0 and not e["issues"]
    assert e["slots"][0]["slot"] == "aura"
    # as good as trying every combination of the scored general mods (with that aura)
    frame, w = cat.frame, wb.goal_weights(cat.frame, None, wb.GOALS["balanced"], "squad")
    aura = [(cat.mods[e["slots"][0]["id"]], 5)]
    pool = [(m, m.max_rank) for m in cat.mods.values() if not m.aura and m.stats() and not m.utility]
    base = fr.totals(frame, [])["effective_health"]
    best = max(
        fr.score(frame, w, [*c, *aura], base, {"strength": 0.6})  # Molt Augmented at full stacks
        for k in range(0, 8)
        for c in combinations(pool, k)
        if len({m.exclusive for m, _ in c}) == k
    )
    assert [a["id"] for a in out["spec"]["arcanes"]] == ["/Arc/Molt"]
    assert e["score"] >= 100 * best - 1e-6  # the Exilus slot can only add


def test_fill_keeps_what_you_placed(con):
    cat = wb.frame_catalog(con, SARYN)
    s = spec(s4=("/M/SteelFiber", 10, "AP_DEFENSE"))
    out = wb.optimize_frame(cat, s, keep=True)
    assert out["spec"]["slots"][3]["id"] == "/M/SteelFiber" and out["spec"]["slots"][3]["pol"] == "AP_DEFENSE"
    assert sum(1 for x in out["spec"]["slots"] if x["id"]) > 1


def test_optimize_with_owned_mods_only(con):
    cat = wb.frame_catalog(con, SARYN)
    owned = {"/M/Intensify": 5, "/M/Vitality": 2, "/A/Physique": 5}
    out = wb.optimize_frame(cat, {}, owned=owned, owned_only=True, keep=False)
    used = {x["id"]: x["rank"] for x in out["eval"]["slots"]}
    assert set(used) <= set(owned) and used.get("/M/Vitality") == 2


def test_shards_and_tauforged(con):
    cat = wb.frame_catalog(con, SARYN)
    s = spec()
    s["shards"] = ["strength", "health", "", "", ""]
    s["tauforged"] = True
    e = wb.evaluate_frame(cat, s)
    assert e["stats"]["strength"] == pytest.approx(1.15)
    assert e["stats"]["health"] == pytest.approx(cat.frame.health + 225)


# -- weapons -------------------------------------------------------------------------------------


def wspec(*uids, **kw) -> dict:
    s = wb.clean_spec("weapon", kw)
    for i, u in enumerate(uids):
        if u:
            s["slots"][i].update(id=u, rank=10 if u == "/GM/Serration" else 5)
    return s


def test_weapon_eval_combines_elements_in_slot_order(con):
    cat = wb.weapon_catalog(con, "/G")
    s = wspec("/GM/Heat", "/GM/Cold", "/GM/Toxin", "/GM/Elec")  # Blast + Corrosive
    e = wb.evaluate_weapon(cat, s, goal="sp_survival")
    assert "blast" in dict(e["elements"]) and "corrosive" in dict(e["elements"])
    flip = wspec("/GM/Cold", "/GM/Toxin", "/GM/Heat", "/GM/Elec")  # Viral + Radiation
    e2 = wb.evaluate_weapon(cat, flip, goal="sp_survival")
    assert "viral" in dict(e2["elements"]) and "blast" not in dict(e2["elements"])
    # the tip names an order that's better when the placed one isn't best
    worse = e if e["score"] < e2["score"] else e2
    assert worse["reorder"] and worse["reorder"]["gain"] > 0 and "slot order" in worse["reorder"]["text"]


def test_weapon_goal_sets_the_enemy_level(con):
    cat = wb.weapon_catalog(con, "/G")
    s = wspec("/GM/Serration")
    sp = wb.evaluate_weapon(cat, s, goal="sp_survival")
    fast = wb.evaluate_weapon(cat, s, goal="fast_clear")
    assert "level 135" in sp["notes"][0] and "level 35" in fast["notes"][0]
    s["context"]["level"] = "none"  # your own choice beats the goal's
    assert "without armor" in wb.evaluate_weapon(cat, s, goal="sp_survival")["notes"][0]


def test_weapon_capacity_exilus_and_riven(con):
    cat = wb.weapon_catalog(con, "/G")
    s = wspec("/GM/Split", "riven", riven={"text": "+100% Multishot\n-20% Zoom", "drain": 12})
    s["slots"][0]["pol"] = "AP_DEFENSE"  # Split Chamber (Naramon) in a Vazarin slot: 20 x 1.25
    s["exilus"].update(id="/GM/Serration", rank=10)  # not exilus-capable
    e = wb.evaluate_weapon(cat, s)
    rows = {r["slot"]: r for r in e["slots"]}
    assert rows["1"]["drain"] == 25 and rows["2"]["drain"] == 12
    assert "exilus" not in rows and any("Exilus" in x for x in e["issues"])
    assert e["stats"]["multishot"] == pytest.approx(1 + 0.9 + 1.0)
    assert any("Zoom" in n for n in e["notes"])


def test_weapon_rank_and_optimize(con):
    cat = wb.weapon_catalog(con, "/G")
    r = wb.rank_weapon_slot(cat, wspec(), "1", goal="balanced")
    assert r["unit"] == "percent" and r["rows"][0]["points"] > 0
    for row in r["rows"][:3]:  # each row is that mod alone in slot 1, against the empty build
        alone = wb.evaluate_weapon(cat, wspec(row["id"]), goal="balanced")["score"]
        empty = wb.evaluate_weapon(cat, wspec(), goal="balanced")["score"]
        assert row["points"] == pytest.approx(alone / empty - 1)
    assert all(a["points"] >= b["points"] for a, b in zip(r["rows"], r["rows"][1:], strict=False))
    assert "Steady Hands" in {u["name"] for u in r["unscored"]}
    assert "% damage for balanced" in r["rows"][0]["why"]
    out = wb.optimize_weapon(cat, {}, goal="balanced", keep=False)
    names = {x["name"] for x in out["eval"]["slots"]}
    assert {"Serration", "Split Chamber"} <= names
    assert out["eval"]["capacity"]["left"] >= 0
    # nothing placed by hand beats it by more than the element order tip
    assert out["eval"]["reorder"] is None


# -- saved builds and sharing --------------------------------------------------------------------


def _build() -> dict:
    return {
        "name": "Spores\n<b>tank</b>",
        "goal": "sp_survival",
        "team": "solo",
        "parts": {
            "frame": {
                "item": SARYN,
                "item_name": "Saryn Prime",
                "spec": spec(s1=("/M/Intensify", 5, "AP_ATTACK")),
            }
        },
    }


def test_clean_spec_drops_junk():
    s = wb.clean_spec(
        "frame",
        {
            "slots": [{"id": "x" * 999, "rank": "9999", "pol": "BAD"}, "junk"] * 9,
            "shards": ["armor", "nope"],
            "evil": 1,
        },
    )
    assert len(s["slots"]) == 8 and len(s["slots"][0]["id"]) == 300 and s["slots"][0]["rank"] == 30
    assert (
        s["slots"][0]["pol"] == ""
        and s["slots"][1]["id"] == ""
        and s["shards"] == ["armor", ""]
        and "evil" not in s
    )
    w = wb.clean_spec("weapon", {"context": {"combo": "inf", "level": "x"}, "incarnon": {"mode": "hax"}})
    assert w["context"]["combo"] == 12.0 and w["context"]["level"] == "" and w["incarnon"]["mode"] == ""


def test_store_save_duplicate_delete(tmp_path: Path):
    store = wb.BuildStore(tmp_path / "builds.json")
    a = store.save(_build())
    assert (
        len(a["id"]) == 12 and a["name"] == "Spores<b>tank</b>"
    )  # control characters dropped; escaped by the page
    a["name"] = "Renamed"
    b = store.save(a)
    assert (
        b["id"] == a["id"]
        and b["created"] == a["created"]
        and [x["name"] for x in store.all()] == ["Renamed"]
    )
    c = store.duplicate(a["id"])
    assert c["id"] != a["id"] and c["name"] == "Renamed (copy)" and len(store.all()) == 2
    assert store.delete(a["id"]) and not store.delete(a["id"])
    assert [x["id"] for x in store.all()] == [c["id"]]
    assert json.loads((tmp_path / "builds.json").read_text(encoding="utf-8"))["version"] == 1
    assert not list(tmp_path.glob(".builds.json.*"))  # no temporary files left behind
    with pytest.raises(KeyError):
        store.duplicate("000000000000")


def test_store_survives_a_damaged_file(tmp_path: Path):
    p = tmp_path / "builds.json"
    p.write_text("{not json", encoding="utf-8")
    store = wb.BuildStore(p)
    assert store.all() == []
    store.save(_build())
    assert len(store.all()) == 1


def test_store_limit(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(wb, "MAX_BUILDS", 2)
    store = wb.BuildStore(tmp_path / "builds.json")
    store.save(_build())
    store.save(_build())
    with pytest.raises(ValueError, match="2 saved builds"):
        store.save(_build())


def test_share_as_text_round_trip(con):
    b = wb.clean_build(_build())
    text = wb.export_text(b, wb.names_for(con, b))
    assert "Goal: Steel Path survival and endurance (Solo)" in text
    assert "1: Intensify rank 5, Madurai slot" in text and "Warframe: Saryn Prime" in text
    back = wb.decode_build("Look at this:\n" + text + "\nthanks")
    assert back["parts"] == b["parts"] and back["name"] == b["name"] and back["id"] == ""
    for bad in ("no code here", "OWF1:!!!!", "OWF1:" + "A" * 30):
        with pytest.raises(ValueError):
            wb.decode_build(bad)
    assert math.isfinite(len(wb.encode_build(b)))


# -- the routes ----------------------------------------------------------------------------------


@pytest.fixture
def server(tmp_path: Path):
    from openwarframe.app.server import AppState, make_handler
    from openwarframe.config import Settings

    _db(tmp_path / "codex.sqlite").close()
    state = AppState(Settings(home=tmp_path))
    state.cache = {"meta": {"mr": 1}, "items": [], "relics": [], "blueprints": []}
    state.cache_fp = state._fingerprint()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", state
    srv.shutdown()
    srv.server_close()


def _get(base, path):
    return json.loads(urllib.request.urlopen(base + path).read())


def _token(base):
    """The launch token the server puts in its page; every POST must carry it."""
    page = urllib.request.urlopen(base + "/").read().decode("utf-8")
    return re.search(r'name="openwarframe-token" content="([^"]+)"', page).group(1)


def _post(base, path, body, origin=None):
    headers = {"Content-Type": "application/json", "X-OpenWarframe-Token": _token(base)}
    if origin:
        headers["Origin"] = origin
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST", headers=headers)
    return json.loads(urllib.request.urlopen(req).read())


def test_routes_end_to_end(server):
    base, state = server
    meta = _get(base, "/api/workbench/builds")
    assert meta["builds"] == [] and {g["key"] for g in meta["goals"]} >= {"sp_survival", "fast_clear", "boss"}
    assert meta["inventory"] is False and meta["polarities"]["AP_ATTACK"] == "Madurai"
    cat = _get(base, "/api/workbench/catalog?kind=frame&id=" + urllib.request.quote(SARYN, safe=""))
    assert cat["name"] == "Saryn Prime" and len(cat["abilities"]) == 4
    assert "error" in _get(base, "/api/workbench/catalog?kind=frame&id=/Lotus/Nope")
    assert "error" in _get(base, "/api/workbench/catalog?kind=weapon&id=/M/Intensify")
    body = {
        "kind": "frame",
        "item": SARYN,
        "spec": spec(s1=("/M/Intensify", 5)),
        "goal": "boss",
        "team": "solo",
    }
    e = _post(base, "/api/workbench/eval", body)
    assert e["goal"] == "boss" and e["stats"]["strength"] == pytest.approx(1.3)
    r = _post(base, "/api/workbench/rank", {**body, "slot": "2"})
    assert r["rows"] and r["headline"]
    o = _post(base, "/api/workbench/optimize", {**body, "keep": True})
    assert o["spec"]["slots"][0]["id"] == "/M/Intensify" and o["eval"]["capacity"]["left"] >= 0
    w = _post(base, "/api/workbench/optimize", {"kind": "weapon", "item": "/G", "spec": {}, "keep": False})
    assert w["eval"]["item"] == "Testgun"
    build = {**_build(), "parts": {"frame": {"item": SARYN, "item_name": "Saryn Prime", "spec": o["spec"]},
                                   "primary": {"item": "/G", "item_name": "Testgun", "spec": w["spec"]}}}  # fmt: skip
    saved = _post(base, "/api/workbench/save", {"build": build})["build"]
    dup = _post(base, "/api/workbench/duplicate", {"id": saved["id"]})["build"]
    cmp_ = _post(
        base, "/api/workbench/compare", {"ids": [saved["id"], dup["id"], "nope"], "goal": "fast_clear"}
    )
    assert len(cmp_["builds"]) == 2 and cmp_["builds"][0]["goal"] == "fast_clear"
    assert cmp_["builds"][0]["parts"]["frame"]["score"] == pytest.approx(
        cmp_["builds"][1]["parts"]["frame"]["score"]
    )
    text = _post(base, "/api/workbench/export", {"id": saved["id"]})["text"]
    assert "Primary: Testgun" in text and "points for steel path" in text and "OWF1:" in text
    imported = _post(base, "/api/workbench/import", {"text": text})["build"]
    assert imported["id"] == "" and imported["parts"]["primary"]["item"] == "/G"
    assert _post(base, "/api/workbench/delete", {"id": dup["id"]})["deleted"] is True
    assert [b["id"] for b in _get(base, "/api/workbench/builds")["builds"]] == [saved["id"]]
    assert (state.settings.home / "builds.json").exists()


def test_routes_refuse_other_sites_and_bad_input(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base, "/api/workbench/save", {"build": _build()}, origin="https://evil.example")
    assert err.value.code == 403
    req = urllib.request.Request(base + "/api/workbench/builds", headers={"Origin": "https://evil.example"})
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req)
    assert err.value.code == 403
    assert "error" in _post(base, "/api/workbench/eval", {"kind": "frame"})
    assert "error" in _post(base, "/api/workbench/duplicate", {"id": "nope"})
    with pytest.raises(urllib.error.HTTPError) as err:  # a damaged code is a 400 with the reason
        _post(base, "/api/workbench/import", {"text": "nothing"})
    assert err.value.code == 400 and "No build code" in json.loads(err.value.read())["error"]


def test_page_has_the_workbench():
    from openwarframe.app.server import page_source

    page = page_source()
    assert '{id:"workbench", label:"Build workbench"' in page and "function renderWorkbench()" in page
    assert '"/api/workbench/eval"' in page and 'data-wbopen="' in page
    assert (
        'aria-label="Polarity of ' in page
        and 'aria-label="Mod in ' in page
        and 'aria-label="Rank of the mod in ' in page
    )
