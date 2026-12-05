"""Regression tests for the reliability findings of the 0.26.0 audit (F-06 to F-12, F-20, F-32 to F-35)."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from openwarframe import fsutil
from openwarframe.app import server as srv
from openwarframe.app.live import _objs
from openwarframe.app.server import AppServer, AppState, friendly_error
from openwarframe.config import Settings
from openwarframe.http import prune_cache
from openwarframe.inventory.parse import parse_inventory


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
def test_atomic_write_waits_for_a_reader(tmp_path: Path):
    """F-07: a reader holding the file open for a moment no longer makes the write fail."""
    target = tmp_path / "app-prefs.json"
    target.write_text("{}")
    fh = open(target, "rb")  # noqa: SIM115 - closed by the timer below
    threading.Timer(0.15, fh.close).start()
    fsutil.atomic_write_text(target, '{"ok": true}')
    assert json.loads(target.read_text()) == {"ok": True}


def test_replace_gives_up_after_its_wait(tmp_path: Path, monkeypatch):
    calls = []

    def refuse(src, dst):
        calls.append(1)
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(fsutil.os, "replace", refuse)
    monkeypatch.setattr(fsutil.sys, "platform", "win32")
    with pytest.raises(PermissionError):
        fsutil.replace(tmp_path / "a", tmp_path / "b", wait=0.1)
    assert len(calls) > 1  # it tried again before giving up


def test_damaged_prefs_are_kept_aside(tmp_path: Path, caplog):
    """F-09: a damaged prefs file is set aside, not silently overwritten by the next save."""
    state = AppState(Settings(home=tmp_path))
    state.prefs_path.write_text('{"goals": [{"id": "x"}], "settings": {"compact": true}')  # cut short
    with caplog.at_level(logging.WARNING):
        assert state.get_prefs() == {}
    bad = list(tmp_path.glob("app-prefs.bad-*.json"))
    assert len(bad) == 1 and '"goals"' in bad[0].read_text()
    assert "kept it as" in caplog.text
    state.save_prefs(json.dumps({"settings": {"compact": False}}).encode())
    assert '"goals"' in bad[0].read_text()  # still recoverable after a save


def test_wrong_typed_prefs_key_is_copied_before_it_is_dropped(tmp_path: Path):
    state = AppState(Settings(home=tmp_path))
    state.prefs_path.write_text(json.dumps({"goals": {"not": "a list"}, "settings": {"a": 1}}))
    assert state.get_prefs() == {"settings": {"a": 1}}
    (bad,) = tmp_path.glob("app-prefs.bad-*.json")
    assert json.loads(bad.read_text())["goals"] == {"not": "a list"}


def test_inventory_with_odd_values_still_loads():
    """F-06: one oddly typed row is skipped instead of rejecting the whole inventory."""
    inv = parse_inventory(
        {
            "Suits": [1, "x", None, {"ItemType": {"a": 1}}, {"ItemType": "/Lotus/Frame", "XP": "1.5"}],
            "MiscItems": [
                {"ItemType": "/Lotus/Ore", "ItemCount": {"$numberLong": "12"}},
                {"ItemType": "/Lotus/Bad", "ItemCount": "lots"},
            ],
            "PendingRecipes": [{"ItemType": 5}, {"ItemType": ["x"]}, {"ItemType": "/Lotus/R"}],
            "Upgrades": [{"ItemType": "/Lotus/Mod", "UpgradeFingerprint": "not json"}],
            "Recipes": "not a list",
            "RawUpgrades": [{"ItemType": "/Lotus/Raw", "ItemCount": 2.0}],
        }
    )
    assert inv.equipment == {"/Lotus/Frame": 1} and inv.equipment_xp["/Lotus/Frame"] == 1
    assert inv.misc == {"/Lotus/Ore": 12}
    assert [p["recipe"] for p in inv.pending] == ["/Lotus/R"]
    assert inv.mods["/Lotus/Mod"]["ranks"] == [0] and inv.mods["/Lotus/Raw"]["unranked"] == 2


def test_inventory_that_is_not_one_says_what_to_do():
    with pytest.raises(ValueError, match="Get inventory"):
        parse_inventory({"hello": 1})
    with pytest.raises(ValueError, match="Get inventory"):
        parse_inventory(["Suits"])  # type: ignore[arg-type]


def test_snapshots_thin_out_to_one_a_week(tmp_path: Path):
    """F-11: the newest 30 snapshots stay, older ones thin out to the newest of each week."""
    from openwarframe.account.store import SnapshotStore

    store = SnapshotStore(tmp_path)
    start = datetime(2026, 1, 1, 12, tzinfo=UTC)
    for day in range(90):
        when = start + timedelta(days=day)
        (tmp_path / f"{when:%Y-%m-%dT%H%M%SZ}.json").write_text("{}")
    (tmp_path / "notes.json").write_text("{}")  # not a snapshot name: never touched
    removed = store.prune()
    left = sorted(p.stem for p in tmp_path.glob("*.json") if p.stem != "notes")
    assert removed > 0 and (tmp_path / "notes.json").exists()
    assert left[-30:] == [f"{start + timedelta(days=d):%Y-%m-%dT%H%M%SZ}" for d in range(60, 90)]
    old_weeks = [datetime.strptime(n, "%Y-%m-%dT%H%M%SZ").isocalendar()[:2] for n in left[:-30]]
    assert len(old_weeks) == len(set(old_weeks))  # one per week


def test_cache_prune_removes_old_temp_files(tmp_path: Path):
    old = tmp_path / ".abc.json.x1y2.tmp"
    new = tmp_path / ".def.json.z3.tmp"
    old.write_text("x")
    new.write_text("x")
    week_ago = time.time() - 7 * 86400
    os.utime(old, (week_ago, week_ago))
    prune_cache(tmp_path)
    assert not old.exists() and new.exists()


def test_world_state_sections_tolerate_odd_values():
    """F-34: a null or odd section counts as empty instead of blanking the Live tab."""
    assert _objs(None) == [] and _objs("x") == [] and _objs({"a": 1}) == []
    assert _objs([{"a": 1}, None, 3, "s"]) == [{"a": 1}]


def test_price_bases_work_with_a_hash_in_the_data_path(tmp_path: Path):
    """F-33: "#" in the data folder no longer cuts the database path short."""
    home = tmp_path / "user#1 100%"
    home.mkdir()
    settings = Settings(home=home)
    settings.ensure_dirs()
    conn = sqlite3.connect(settings.codex_path)
    conn.execute("CREATE TABLE market_item (slug TEXT, tags TEXT)")
    conn.execute("INSERT INTO market_item VALUES ('serration', '[\"mod\"]')")
    conn.commit()
    conn.close()
    assert "serration" in AppState(settings)._price_bases({"serration"})


def test_update_flag_resets_after_an_unexpected_error(tmp_path: Path, monkeypatch):
    """F-32: any failure lets the player try the update again."""
    from openwarframe.app import updater

    state = AppState(Settings(home=tmp_path))
    state.update_info = {"current": "0.1", "latest": "9.9.9", "newer": True, "kind": "zip",
                         "can_install": True, "url": "u"}  # fmt: skip
    monkeypatch.setattr(state, "check_for_update", lambda: state.update_info)
    state.release = {"tag_name": "v9.9.9", "assets": []}

    def boom(*_a, **_k):
        raise KeyError("browser_download_url")

    monkeypatch.setattr(updater, "download", boom)
    r = state.install_update()
    assert "error" in r and not state.updating


def test_friendly_errors_say_what_to_do():
    """F-21: the page shows a cause and a next step, not Python's text."""
    req = httpx.Request("GET", "https://example.invalid/")
    assert "readable JSON" in friendly_error(json.JSONDecodeError("Expecting value", "", 0))
    assert "Check your internet" in friendly_error(httpx.ConnectError("boom", request=req), "load prices")
    resp = httpx.Response(429, request=req)
    assert "slow down" in friendly_error(httpx.HTTPStatusError("x", request=req, response=resp))
    assert "disk is full" in friendly_error(OSError(28, "No space left on device"))
    assert friendly_error(ValueError("Pick a frame first.")) == "Pick a frame first."
    assert "log file" in friendly_error(ValueError("invalid literal for int()"))


def test_unhandled_request_errors_reach_the_log(caplog):
    """F-12: the windowed build has no console, so the server logs what a handler missed."""
    server = AppServer.__new__(AppServer)  # handle_error needs no socket
    try:
        raise RuntimeError("handler blew up")
    except RuntimeError:
        with caplog.at_level(logging.ERROR, logger=srv.log.name):
            server.handle_error(None, ("127.0.0.1", 5000))
    assert "handler blew up" in caplog.text


def test_price_checks_report_how_many_failed(tmp_path: Path, monkeypatch):
    """F-20: the page can tell "no prices" from "warframe.market could not be reached"."""
    import openwarframe.sources.static.market as market

    state = AppState(Settings(home=tmp_path))
    rows = [{"id": f"r{i}", "slug": f"s{i}"} for i in range(3)]
    monkeypatch.setattr(state, "build", lambda force=False: {"relics": rows})
    monkeypatch.setattr(srv.time, "sleep", lambda s: None)

    def offline(client, slug, **k):
        raise httpx.ConnectError("offline", request=httpx.Request("GET", "https://x"))

    monkeypatch.setattr(market, "top_prices", offline)
    stats: dict = {}
    assert state.fetch_prices([r["id"] for r in rows], stats=stats) == {}
    assert stats == {"failed": 3, "rate_limited": False}
