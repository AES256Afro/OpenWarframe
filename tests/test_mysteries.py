"""Fornax Informer mysteries: clue pickups from EE.log, the clue record, the Mysteries page."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from openwarframe.app.server import AppState, page_source
from openwarframe.config import Settings
from openwarframe.guide.kb import kb_dir
from openwarframe.guide.mysteries import build_mysteries, load_mysteries, people, place_label
from openwarframe.live.clues import (
    ClueParser,
    ClueWatcher,
    Place,
    apply_events,
    empty_ledger,
    load_ledger,
    place_of,
    set_by_hand,
)

FLAGS = ("Lastbloom", "Manifold", "Rustgarden")

# Line shapes copied from a real EE.log (game build 2026.12.18.12.51); the session started
# 14:52:36 UTC, so t=2303.006 is 15:30:59 UTC.
LOG = """\
0.068 Sys [Diag]: Build Label: 2026.12.18.12.51 Retail Windows x64 [Stripped]
0.069 Sys [Diag]: Current time: Sat Dec 19 08:52:36 2026 [UTC: Sat Dec 19 14:52:36 2026]
8.469 Sys [Info]: ===[ Game successfully connected to: /Lotus/Levels/Proc/PlayerShip/AeA2.lp ]===
715.750 Sys [Info]: ===[ Game successfully connected to: /Lotus/Levels/Proc/TauFornax/DocksToJunkyardSurvival/KDFwwIDQ.lp ]===
1558.503 Sys [Info]: Dialogue: Boolean Rustgarden7
1558.829 Script [Error]: Failed to created child context for function , script: /Lotus/Scripts/TauFornax/TauCluePickup.lua
2285.206 Sys [Info]: ===[ Game successfully connected to: /Lotus/Levels/Proc/TauFornax/DocksHub/APQA.lp ]===
2303.006 Sys [Info]: Dialogue: Boolean Manifold1
5454.726 Script [Info]: EidolonMP.lua: EIDOLONMP: Level: /Lotus/Levels/Proc/TauFornax/CasinoToDocksNightWalk
6992.890 Sys [Info]: Dialogue: Boolean Manifold10
11456.665 Script [Info]: EidolonMP.lua: EIDOLONMP: Level: /Lotus/Levels/Proc/TauFornax/JunkyardHub
11557.622 Sys [Info]: Dialogue: Boolean Accuse
11557.622 Sys [Info]: Dialogue: Boolean Lastbloom
11557.622 Sys [Info]: Dialogue: Boolean DMLaryndeClue10
13034.496 Sys [Info]: Dialogue: Boolean DMLaryndeFinale
13034.496 Sys [Info]: Dialogue: Boolean DMGarvonAccused
13100.000 Sys [Info]: Dialogue: Boolean Lastbloom
"""


def _events(text: str = LOG):
    p = ClueParser(FLAGS)
    return p, [e for ln in text.splitlines() for e in p.feed(ln)]


def test_the_log_shows_each_clue_with_when_and_where_it_was_picked_up():
    p, ev = _events()
    clues = [(e.flag, e.number, e.place.level if e.place else None) for e in ev if e.kind == "clue"]
    assert clues == [
        ("Rustgarden", 7, "DocksToJunkyardSurvival"),
        ("Manifold", 1, "DocksHub"),
        ("Manifold", 10, "CasinoToDocksNightWalk"),
    ]
    first = next(e for e in ev if e.kind == "clue" and e.flag == "Manifold")
    assert first.time == datetime(2026, 12, 19, 15, 30, 59, 6000, tzinfo=UTC)
    assert p.place == Place("JunkyardHub", ("Junkyard",), "hub")


def test_an_accusation_names_its_case_and_a_lone_case_flag_does_not():
    _, ev = _events()
    accused = [e for e in ev if e.kind == "accused"]
    assert [(e.flag, e.place.level) for e in accused] == [("Lastbloom", "JunkyardHub")]  # not the 13100 one
    endings = [(e.flag, e.detail) for e in ev if e.kind == "ending"]
    assert endings == [("Larynde", "Finale"), ("Garvon", "Accused")]  # DMLaryndeClue10 is not an ending


def test_tau_levels_read_as_hubs_and_routes():
    assert place_of("CasinoHub") == Place("CasinoHub", ("Casino",), "hub")
    assert place_of("CasinoToDocksNightWalk") == Place(
        "CasinoToDocksNightWalk", ("Casino", "Docks"), "nightwalk"
    )
    assert place_of("DocksToJunkyardSurvival").kind == "mission"
    assert place_of("AeA2.lp") is None
    hubs = {"Casino": "Lastbloom Lounge", "Docks": "Manifold 90-BF", "Junkyard": "Elder Rustgarden"}
    assert place_label("CasinoToDocksNightWalk", hubs) == "Nightwalk, Lastbloom Lounge to Manifold 90-BF"
    assert (
        place_label("DocksToJunkyardSurvival", hubs) == "Survival mission, Manifold 90-BF to Elder Rustgarden"
    )
    assert place_label("JunkyardHub", hubs) == "Elder Rustgarden"
    assert place_label(None, hubs) is None


def test_leaving_tau_clears_where_you_are():
    p, _ = _events(
        LOG
        + "13200.000 Sys [Info]: ===[ Game successfully connected to: /Lotus/Levels/Proc/PlayerShip/AeA1.lp ]===\n"
    )
    assert p.place is None and not p.in_tau


def test_the_record_keeps_the_first_sighting_and_reading_again_changes_nothing():
    kb = load_mysteries(kb_dir())
    _, ev = _events()
    ledger = empty_ledger()
    assert apply_events(ledger, ev, people(kb)) is True
    assert ledger["found"]["Manifold"]["1"]["where"] == "DocksHub"
    assert ledger["accused"]["Lastbloom"].startswith("2026-12-19T18:05:13")
    assert set(ledger["endings"]["Lastbloom"]) == {"LaryndeFinale", "GarvonAccused"}
    assert apply_events(ledger, ev, people(kb)) is False


def test_a_damaged_record_starts_fresh(tmp_path: Path):
    bad = tmp_path / "clues.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load_ledger(bad) == empty_ledger()
    bad.write_text(
        json.dumps({"found": [], "accused": {"Manifold": "2026-12-19T00:00:00+00:00"}}), encoding="utf-8"
    )
    got = load_ledger(bad)
    assert got["found"] == {} and got["accused"] == {"Manifold": "2026-12-19T00:00:00+00:00"}


def test_the_knowledge_file_matches_the_game_flags():
    kb = load_mysteries(kb_dir())
    cases = kb["cases"]
    assert [c["flag"] for c in cases] == list(FLAGS)
    for c in cases:
        spots = c["spots"]
        assert len(spots) == c["clues"], c["id"]
        assert sum(s["area"] == "inside" for s in spots) == c["inside"], c["id"]
        assert c["answer"]["culprit"] and c["answer"]["finish"] and c["people"]
    assert people(kb)["Takka"] == "Manifold"  # the game's flag says DMTakkaAccused


def _built(ledger: dict, **kw) -> dict:
    return build_mysteries(load_mysteries(kb_dir()), ledger, **kw)


def test_missing_clues_and_what_is_findable_where_you_are():
    kb = load_mysteries(kb_dir())
    _, ev = _events()
    ledger = empty_ledger()
    apply_events(ledger, ev, people(kb))
    now = datetime(2026, 12, 19, 19, 0, tzinfo=UTC)
    out = _built(ledger, here=place_of("DocksToJunkyardNightWalk"), now=now, log={"live": True})
    by = {c["id"]: c for c in out["cases"]}
    man = by["manifold"]
    assert man["have"] == 2 and [x["n"] for x in man["clues"] if not x["found"]] == [2, 3, 4, 5, 6, 7, 8, 9]
    assert man["clues"][9]["where"] == "Nightwalk, Lastbloom Lounge to Manifold 90-BF"
    assert (
        man["here"] == "outside" and by["rustgarden"]["here"] == "outside" and by["lastbloom"]["here"] is None
    )
    assert by["lastbloom"]["accused_today"] and by["lastbloom"]["solved_at"]
    assert not by["manifold"]["accused_today"] and by["manifold"]["solved_at"] is None
    assert out["here"]["label"] == "Nightwalk, Manifold 90-BF to Elder Rustgarden" and out["here"]["live"]
    # the next day the accusation lock is gone
    later = _built(ledger, now=datetime(2026, 12, 20, 0, 1, tzinfo=UTC))
    assert not next(c for c in later["cases"] if c["id"] == "lastbloom")["accused_today"]
    assert later["next_reset"] == "2026-12-21T00:00:00+00:00"


def test_a_clue_marked_by_hand_wins_and_can_be_undone():
    ledger = empty_ledger()
    ledger["found"]["Manifold"] = {"7": {"at": "2026-12-19T18:00:00+00:00", "where": "DocksHub"}}
    set_by_hand(ledger, "Rustgarden", 1, True)
    set_by_hand(ledger, "Manifold", 7, False)
    by = {c["id"]: c for c in _built(ledger)["cases"]}
    assert {"found": True, "marked": True}.items() <= by["rustgarden"]["clues"][0].items()
    assert by["manifold"]["clues"][6]["found"] is False and by["manifold"]["clues"][6]["marked"] is False
    set_by_hand(ledger, "Manifold", 7, None)
    assert {c["id"]: c for c in _built(ledger)["cases"]}["manifold"]["clues"][6]["found"] is True


def test_the_app_follows_the_log_and_saves_marks_per_account(tmp_path: Path):
    log_file = tmp_path / "EE.log"
    log_file.write_text(LOG, encoding="utf-8")
    s = Settings(home=tmp_path / "home", account_id="a" * 24)
    state = AppState(s)
    state.clue_watcher = ClueWatcher(FLAGS, path=log_file)
    out = state.mysteries()
    assert out["available"] and out["log"]["found"]
    assert {c["id"]: c["have"] for c in out["cases"]} == {"lastbloom": 0, "manifold": 2, "rustgarden": 1}
    saved = json.loads((s.account_dir / "clues.json").read_text(encoding="utf-8"))
    assert "10" in saved["found"]["Manifold"]
    # the game writes more; only the new part is read
    with log_file.open("a", encoding="utf-8") as f:
        f.write("13633.578 Sys [Info]: Dialogue: Boolean Manifold9\n")
    out = state.mysteries(change={"case": "rustgarden", "clue": 2, "found": True})
    by = {c["id"]: c for c in out["cases"]}
    assert by["manifold"]["have"] == 3 and by["rustgarden"]["have"] == 2
    with pytest.raises(ValueError):
        state.mysteries(change={"case": "rustgarden", "clue": 10, "found": True})
    with pytest.raises(ValueError):
        state.mysteries(change={"case": "nope", "clue": 1, "found": True})


def test_without_a_game_log_the_page_still_works(tmp_path: Path):
    state = AppState(Settings(home=tmp_path / "home", account_id="a" * 24))
    state.clue_watcher = ClueWatcher(FLAGS, path=tmp_path / "missing" / "EE.log")
    out = state.mysteries()
    assert out["available"] and out["log"] == {"found": False} and out["here"] is None


def test_the_page_has_the_mysteries_view():
    page = page_source()
    assert '{id:"clues", label:"Mysteries"' in page
    assert "function renderClues" in page and 'VIEW==="clues"' in page
    assert "/api/mysteries" in page
