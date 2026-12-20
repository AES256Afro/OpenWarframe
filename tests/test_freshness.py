"""Milestone 7: fresh data and quality of life. No network."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from openwarframe.account import SnapshotStore, parse_profile
from openwarframe.app import server as server_mod
from openwarframe.app.data import build_app_data
from openwarframe.app.server import AppState, _version_tuple, page_source
from openwarframe.codex import Codex
from openwarframe.config import Settings
from openwarframe.inventory import parse_inventory
from test_account import _profile
from test_app import INVENTORY
from test_codex_build import codex_path  # noqa: F401
from test_guide import _report

PAGE = page_source()


def _snapshot_at(settings: Settings, hours_ago: float) -> None:
    taken = datetime.now(UTC) - timedelta(hours=hours_ago)
    SnapshotStore(settings.snapshots_dir).save(parse_profile(_profile(), taken_at=taken))


# -- game data ------------------------------------------------------------------------------


def test_offline_after_an_update_keeps_using_the_old_game_data(
    tmp_path: Path,
    codex_path: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
):
    import openwarframe.codex as codex_mod

    s = Settings(home=tmp_path)
    s.codex_path.write_bytes(codex_path.read_bytes())
    with sqlite3.connect(s.codex_path) as c:  # one schema behind, still readable
        c.execute("UPDATE source_version SET version = '2' WHERE source = 'schema'")

    def offline(settings, **_):
        raise OSError("no network")

    monkeypatch.setattr(codex_mod, "update_codex", offline)
    state = AppState(s)
    assert state.ensure_codex() is None
    assert "could not be updated" in state.codex_warning and "no network" in state.codex_warning


def test_game_data_date_and_unknown_blueprints_are_reported(codex_path: Path):  # noqa: F811
    extra = [
        "/New/Thing",
        # Helminth abilities and Vey Hek's old key sit in Recipes but no game data update adds them
        "/Lotus/Types/Recipes/AbilityOverrides/RhinoRoarBlueprint",
        "/Lotus/Types/Recipes/AbilityOverrides/HelminthShieldsBlueprint",
        "/Lotus/Types/Keys/VeyHekKeyBlueprint",
    ]
    recipes = INVENTORY["Recipes"] + [{"ItemType": t, "ItemCount": 1} for t in extra]
    inv = parse_inventory({**INVENTORY, "Recipes": recipes})
    meta = build_app_data(_report(), Codex(codex_path), inv)["meta"]
    assert meta["unknown_blueprints"] == 1
    assert meta["game_data"]  # when the public export was downloaded


# -- the profile on open ------------------------------------------------------------------------


@pytest.mark.parametrize(("hours", "synced"), [(30, True), (2, False)])
def test_an_old_profile_is_fetched_again_on_open(tmp_path: Path, hours: float, synced: bool):
    s = Settings(home=tmp_path, account_id="a" * 24)
    _snapshot_at(s, hours)
    state = AppState(s)
    calls: list[str] = []
    state.sync = lambda: calls.append("sync")
    state.build = lambda force=False: calls.append("build")
    state.refresh_on_open()
    assert calls == (["sync"] if synced else ["build"])
    assert abs(state.profile_age_hours() - hours) < 0.1


def test_a_failed_refresh_on_open_still_shows_the_data(tmp_path: Path):
    s = Settings(home=tmp_path, account_id="a" * 24)
    _snapshot_at(s, 48)
    state = AppState(s)
    calls: list[str] = []

    def offline():
        raise OSError("offline")

    state.sync = offline
    state.build = lambda force=False: calls.append("build")
    state.refresh_on_open()
    assert calls == ["build"]


# -- new versions ----------------------------------------------------------------------------


def test_versions_compare_as_numbers():
    assert _version_tuple("v0.10.0") > _version_tuple("0.9.9")
    assert _version_tuple("garbage") < _version_tuple("0.0.1")


def test_the_update_check_reports_newer_releases_and_can_be_turned_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from openwarframe.http import CachedClient

    monkeypatch.setattr(
        CachedClient, "get_json", lambda self, url, **k: {"tag_name": "v99.0.0", "html_url": "https://x/rel"}
    )
    state = AppState(Settings(home=tmp_path))
    info = state.check_for_update()
    assert info["newer"] is True and info["latest"] == "99.0.0" and info["url"] == "https://x/rel"
    state.save_prefs(json.dumps({"settings": {"check_updates": False}}).encode())
    assert state.check_for_update()["disabled"] is True


# -- export from the app -----------------------------------------------------------------------


def test_export_writes_files_and_only_export_folders_can_be_opened(
    tmp_path: Path,
    codex_path: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
):
    s = Settings(home=tmp_path)
    s.codex_path.write_bytes(codex_path.read_bytes())
    _snapshot_at(s, 1)
    state = AppState(s)
    out = state.export(json.dumps({"formats": ["json", "csv"]}).encode())
    folder = Path(out["folder"])
    assert (folder / "account.json").exists() and [f["format"] for f in out["files"]] == ["json", "csv"]

    opened: list = []
    monkeypatch.setattr(server_mod.subprocess, "Popen", lambda args, **k: opened.append(args))
    monkeypatch.setattr(server_mod.os, "startfile", lambda p: opened.append(p), raising=False)
    state.open_folder(json.dumps({"folder": str(folder)}).encode())
    assert opened
    with pytest.raises(ValueError):
        state.open_folder(json.dumps({"folder": str(tmp_path)}).encode())  # not an export folder


# -- remembered state ---------------------------------------------------------------------------


def test_view_filters_and_the_session_plan_are_saved(tmp_path: Path):
    state = AppState(Settings(home=tmp_path))
    state.save_prefs(
        json.dumps(
            {"views": {"relics": {"F": {"tier": "Axi"}}}, "session": {"plan": {"minutes": 30}}}
        ).encode()
    )
    p = state.get_prefs()
    assert p["views"]["relics"]["F"]["tier"] == "Axi" and p["session"]["plan"]["minutes"] == 30


def test_the_pop_out_remembers_where_it_was_put(tmp_path: Path):
    from openwarframe.app.window import NativeWindows

    w = NativeWindows("http://127.0.0.1:1/", tmp_path / "webview")
    assert w._popout_geometry() == {"width": 440, "height": 300, "x": 40, "y": 40}
    w._save_popout(x=1900, y=120)
    w._save_popout(width=520, height=360)
    assert NativeWindows("u", tmp_path / "webview")._popout_geometry() == {
        "width": 520,
        "height": 360,
        "x": 1900,
        "y": 120,
    }


def test_prices_are_rechecked_after_six_hours():
    assert server_mod.PRICE_MAX_AGE == 6 * 3600


def test_the_page_keeps_time_based_things_current():
    assert "function foundryLeft" in PAGE and "Date.parse(r.ready_at)" in PAGE  # Foundry timers
    assert "setInterval(function(){ if(DATA) loadLive(true); }, 60000);" in PAGE  # Live everywhere
    assert "LIVE.here.log_age_min>120" in PAGE  # stale "you are here"
    assert 'VIEW==="live"||VIEW==="farm"' in PAGE  # one headline per screen
    assert "function goView" in PAGE and "function restoreSession" in PAGE


def test_snapshot_mtime_is_not_used_for_profile_age(tmp_path: Path):
    s = Settings(home=tmp_path, account_id="a" * 24)
    _snapshot_at(s, 50)
    f = next(s.snapshots_dir.glob("*.json"))
    os.utime(f, (time.time(), time.time()))  # touched today, taken two days ago
    assert AppState(s).profile_age_hours() > 48


def test_steel_path_only_filter_is_remembered_and_steers_the_picks():
    # checkbox filters are saved as `true` (functions were lost on restart), with the test in CHECKS
    assert 'bind("fsponly","_sponly",function(r){return r.steel_path},"_nosp");' in PAGE
    assert "if(want===true&&CHECKS[k])" in PAGE
    assert "if(steelPathOnly()) return !!f.steel_path;" in PAGE  # Right now pick and suggestions


# -- syndicate ranks and daily limits: profile, inventory and the daily reset ------------------

RESET = datetime(2026, 12, 19, tzinfo=UTC)  # 00:00 UTC, 18:00 US Central


def _tau_profile(glaive: tuple[int, int], daily: int, taken: datetime):
    profile = {
        "Results": [
            {
                "DisplayName": "Tester",
                "PlayerLevel": 25,
                "Missions": [],
                "Affiliations": [
                    {"Tag": "HighMoonSyndicate", "Title": glaive[0], "Standing": glaive[1]},
                    {"Tag": "TauFornaxSyndicate", "Title": 3, "Standing": 133500},
                ],
                "DailyAffiliation": daily,
                "DailyAffiliationGlaive": daily,
                "DailyAffiliationTaufornax": daily,
            }
        ],
        "Stats": {},
    }
    return parse_profile(profile, taken_at=taken)


def _tau_inventory(synced: datetime):
    return parse_inventory(
        {
            "Suits": [],
            "MiscItems": [],
            "Affiliations": [
                {"Tag": "HighMoonSyndicate", "Title": 4, "Standing": 141000},
                {"Tag": "TauFornaxSyndicate", "Title": 3, "Standing": 133500},
                {"Tag": "NewSyndicate", "Title": 1, "Standing": 500},
            ],
            "DailyAffiliation": 28500,
            "DailyAffiliationGlaive": 27000,
            "DailyAffiliationTaufornax": 28500,
            "LastInventorySync": {"$oid": f"{int(synced.timestamp()):08x}" + "0" * 16},
        }
    )


def _ranks(snap) -> dict[str, tuple[int, int]]:
    return {a.tag: (a.title, a.standing) for a in snap.progression.affiliations}


def test_the_inventory_carries_syndicates_daily_limits_and_when_de_served_it():
    synced = RESET + timedelta(minutes=16, seconds=50)
    inv = _tau_inventory(synced)
    assert inv.affiliations["HighMoonSyndicate"] == (4, 141000)
    assert inv.daily_left == {"Default": 28500, "Glaive": 27000, "Taufornax": 28500}
    assert inv.synced_at == synced
    bare = parse_inventory({"Suits": [], "MiscItems": []})
    assert bare.affiliations is None and bare.daily_left is None and bare.synced_at is None


def test_a_newer_inventory_beats_a_profile_that_lags_the_game():
    from openwarframe.account.sync import with_inventory_standing

    # what happened on 2026-12-18: the profile read 10 minutes after the reset still had
    # yesterday's limits and the old rank; the inventory read 6 minutes later had both
    profile = _tau_profile((3, 139500), 0, RESET + timedelta(minutes=10, seconds=34))
    inv = _tau_inventory(RESET + timedelta(minutes=16, seconds=50))
    merged, info = with_inventory_standing(profile, inv, None, now=RESET + timedelta(minutes=18))
    assert _ranks(merged)["HighMoonSyndicate"] == (4, 141000)
    assert _ranks(merged)["NewSyndicate"] == (1, 500)
    assert merged.progression.daily_affiliations["Glaive"] == 27000
    assert info["source"] == "inventory" and info["note"] is None
    assert profile.progression.daily_affiliations["Glaive"] == 0  # the stored snapshot is left alone
    # a profile read a few minutes after the inventory can still be the older of the two
    later = _tau_profile((3, 139500), 0, RESET + timedelta(minutes=21))
    merged, info = with_inventory_standing(later, inv, None, now=RESET + timedelta(minutes=22))
    assert info["source"] == "inventory" and _ranks(merged)["HighMoonSyndicate"] == (4, 141000)


def test_a_profile_read_well_after_the_inventory_wins():
    from openwarframe.account.sync import with_inventory_standing

    inv = _tau_inventory(RESET - timedelta(hours=5))
    profile = _tau_profile((4, 150000), 20000, RESET + timedelta(hours=1))
    merged, info = with_inventory_standing(profile, inv, None, now=RESET + timedelta(hours=1, minutes=5))
    assert info["source"] == "profile"
    assert _ranks(merged)["HighMoonSyndicate"] == (4, 150000)
    assert merged.progression.daily_affiliations["Glaive"] == 20000
    assert merged.progression.affiliations == profile.progression.affiliations


def test_limits_read_before_the_reset_are_full_after_it():
    from openwarframe.account.sync import daily_standing_cap, with_inventory_standing

    profile = _tau_profile((3, 139500), 0, RESET - timedelta(minutes=10))
    before, _ = with_inventory_standing(profile, None, None, now=RESET - timedelta(minutes=1))
    assert before.progression.daily_affiliations["Glaive"] == 0
    after, info = with_inventory_standing(profile, None, None, now=RESET + timedelta(minutes=1))
    assert daily_standing_cap(25) == 28500
    assert set(after.progression.daily_affiliations.values()) == {28500}
    assert info["note"] is None
    # an inventory from before the reset is full again too
    inv = _tau_inventory(RESET - timedelta(minutes=5))
    after, info = with_inventory_standing(profile, inv, None, now=RESET + timedelta(minutes=1))
    assert info["source"] == "inventory" and after.progression.daily_affiliations["Glaive"] == 28500


def test_a_profile_read_just_after_the_reset_says_it_may_not_show_it():
    from openwarframe.account.sync import with_inventory_standing

    profile = _tau_profile((3, 139500), 0, RESET + timedelta(minutes=10))
    merged, info = with_inventory_standing(profile, None, None, now=RESET + timedelta(minutes=12))
    assert merged.progression.daily_affiliations["Glaive"] == 0  # not guessed
    assert "Get inventory from game" in info["note"]
    _, info = with_inventory_standing(profile, None, None, now=RESET + timedelta(hours=2))
    assert info["note"]  # still the same read
    late = _tau_profile((3, 139500), 0, RESET + timedelta(minutes=45))
    assert with_inventory_standing(late, None, None, now=RESET + timedelta(hours=1))[1]["note"] is None


def test_the_app_rebuilds_at_the_daily_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    class Clock(datetime):
        at = RESET - timedelta(minutes=1)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(server_mod, "datetime", Clock)
    state = AppState(Settings(home=tmp_path, account_id="a" * 24))
    before = state._fingerprint()
    Clock.at = RESET + timedelta(minutes=1)
    assert state._fingerprint() != before


@pytest.mark.parametrize("written", [True, False])
def test_refreshing_an_unchanged_profile_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, written: bool
):
    from openwarframe.account import sync as sync_mod

    s = Settings(home=tmp_path, account_id="a" * 24)
    snap = parse_profile(_profile(), taken_at=RESET)
    monkeypatch.setattr(sync_mod, "sync_profile", lambda settings: (snap, tmp_path / "x.json", written))
    state = AppState(s)
    shared = {"meta": {"player": "Tester"}}
    state.build = lambda force=False: shared
    out = state.sync()
    if written:
        assert "sync_note" not in out["meta"]
    else:
        assert "10 minutes" in out["meta"]["sync_note"]
        assert "sync_note" not in shared["meta"]  # the cached data is not changed
    assert "d.meta.sync_note" in PAGE and "function tauSource" in PAGE and "standing_from" in PAGE


def test_game_running_is_asked_at_most_every_few_seconds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from openwarframe.sources.account import session

    calls = []
    monkeypatch.setattr(session, "SUPPORTED", True)
    monkeypatch.setattr(session, "find_game_pid", lambda: calls.append(1) or 4242)
    state = AppState(Settings(home=tmp_path, platform="pc"))
    assert state.game_running() is True and state.game_running() is True
    assert len(calls) == 1  # the second answer came from the one kept
    state._game_running = (time.monotonic() - server_mod.GAME_RUNNING_MAX_AGE - 1, True)
    monkeypatch.setattr(session, "find_game_pid", lambda: None)
    assert state.game_running() is False


@pytest.mark.parametrize(("supported", "platform"), [(False, "pc"), (True, "ps")])
def test_game_running_is_unknown_where_the_game_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, supported: bool, platform: str
):
    from openwarframe.sources.account import session

    monkeypatch.setattr(session, "SUPPORTED", supported)
    monkeypatch.setattr(session, "find_game_pid", lambda: pytest.fail("no process listing here"))
    assert AppState(Settings(home=tmp_path, platform=platform)).game_running() is None


def test_sidebar_has_one_sync_button_and_a_line_per_source():
    # the three sources keep their ids and busy keys; each line carries its age
    for key, age in (("refresh", "age-profile"), ("grab", "age-inventory"), ("updatedata", "age-gamedata")):
        assert f'class="src" id="{key}" type="button" data-busy="{key}"' in PAGE
        assert f'id="{age}"' in PAGE
    assert 'id="syncnow" type="button" data-busy="syncnow"' in PAGE
    assert "function syncNow()" in PAGE and "refreshProfile(true).then(add)" in PAGE
    # the inventory is read only when the game is there, and game data only when it is old
    assert "if(caps().grab&&GAME_RUNNING) return grab(false, true).then(add);" in PAGE
    assert "d>GAME_DATA_SYNC_DAYS) return updateGameData(true).then(add);" in PAGE
    # the rarely used actions live in a menu that works from the keyboard
    assert 'id="more" type="button" aria-haspopup="menu" aria-expanded="false"' in PAGE
    for item in ("loadinv", "export", "compact"):
        assert f'class="mi" id="{item}" type="button" role="menuitem"' in PAGE
    assert 'if(e.key==="Escape"){ e.preventDefault(); e.stopPropagation(); closeMore(true); }' in PAGE
    # the views scroll by themselves under section headings, so the data block stays in sight
    assert "#tabs{flex:1 1 auto; min-height:0; overflow:auto;" in PAGE
    assert 'var SECTIONS={focus:"Plan", live:"Right now", Warframes:"Gear"' in PAGE
    assert '$("tabs").scrollTop=top;' in PAGE
