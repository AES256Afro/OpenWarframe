"""Game-session reader: pattern search, process scan (on a stand-in process) and download."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from collections import Counter
from pathlib import Path

import httpx
import pytest

from openwarframe.app.server import AppState
from openwarframe.config import Settings, load_settings
from openwarframe.sources.account import session as sess
from openwarframe.sources.account.session import (
    Session,
    SessionError,
    fetch_inventory,
    find_sessions,
    pick_session,
)
from test_app import INVENTORY

ACC = "0123456789abcdef01234567"
OTHER = "fedcba9876543210fedcba98"


def test_find_sessions_counts_well_formed_matches_only():
    buf = (
        b"junk?accountId=" + ACC.encode() + b"&nonce=123456789 more "
        b"?accountId=" + ACC.encode() + b"&nonce=123456789&x=1 "
        b"?accountId=nothex_______________&nonce=1 "
        b"?accountId=" + OTHER.encode() + b"&nonce=55555\x00"  # strings in memory end in a null
    )
    found = find_sessions(buf)
    assert found[(ACC, "123456789")] == 2
    assert found[(OTHER, "55555")] == 1
    assert len(found) == 2


def test_pick_session_prefers_the_configured_account():
    found = Counter({(OTHER, "1111"): 5, (ACC, "2222"): 2})
    assert pick_session(found).account_id == OTHER
    assert pick_session(found, ACC) == Session(ACC, "2222", 2)
    assert pick_session(Counter()) is None


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_inventory_returns_json_and_sends_the_session():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, json=INVENTORY)

    assert fetch_inventory(Session(ACC, "42", 3), _client(handler))["Suits"]
    assert seen == {"accountId": ACC, "nonce": "42"}


def test_fetch_inventory_explains_a_refused_session():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="nope")

    with pytest.raises(SessionError, match="HTTP 403"):
        fetch_inventory(Session(ACC, "42", 3), _client(handler))


@pytest.mark.skipif(sys.platform != "win32", reason="process reading is Windows only")
def test_scan_process_reads_a_stand_in_process():
    code = (
        "import sys,time\n"
        "a='?account'+'Id='+'0123456789abcdef'+'01234567'+'&nonce='+'987654321'\n"
        "keep=[bytearray(a.encode()) for _ in range(3)]\n"
        "print('ready',flush=True)\n"
        "time.sleep(60)\n"
    )
    # a venv python.exe is a launcher that starts the real interpreter as a child process
    exe = getattr(sys, "_base_executable", None) or sys.executable
    proc = subprocess.Popen([exe, "-c", code], stdout=subprocess.PIPE, text=True)  # noqa: S603
    try:
        assert proc.stdout.readline().strip() == "ready"
        found = sess.scan_process(proc.pid, expected_account=ACC)
        assert found is not None
        assert found.account_id == ACC and found.nonce == "987654321" and found.hits >= 3
    finally:
        proc.kill()
        proc.wait()


def test_grab_without_game_explains(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sess, "find_game_pid", lambda: None)
    with pytest.raises(SessionError, match="not running"):
        sess.grab_inventory()


def test_app_asks_for_consent_once_then_saves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENWARFRAME_HOME", str(tmp_path))
    state = AppState(load_settings())
    monkeypatch.setattr(state, "build", lambda force=False: {"ok": True})
    monkeypatch.setattr(sess, "SUPPORTED", True)
    monkeypatch.setattr(sess, "grab_session", lambda account=None: ("ab" * 12, INVENTORY))
    monkeypatch.setattr(state, "sync", lambda: {"ok": True})  # never touch the network

    first = state.grab(accept=False)
    assert first["needs_consent"] and "own risk" in first["risk"]
    assert not state.inventory_path.exists()

    assert state.grab(accept=True) == {"ok": True}
    assert json.loads(state.inventory_path.read_text(encoding="utf-8"))["Suits"]
    assert load_settings().extra["session_reader_ok"] is True
    assert state.grab(accept=False) == {"ok": True}  # no second prompt
    assert isinstance(Settings(home=tmp_path).home, Path)


def test_app_explains_grab_is_windows_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENWARFRAME_HOME", str(tmp_path))
    monkeypatch.setattr(sess, "SUPPORTED", False)
    state = AppState(load_settings())
    with pytest.raises(sess.SessionError, match="only works on Windows"):
        state.grab(accept=True)
    assert not state.session_ok  # no consent is recorded for something that cannot run


def test_a_nonce_cut_off_at_the_end_of_a_block_is_not_counted():
    # the scanner reads memory in overlapping blocks; a copy cut mid-nonce at the end of one
    # block must not rank as a shorter, wrong key (the next block sees it whole)
    full = b"?accountId=" + ACC.encode() + b"&nonce=123456789&"
    found = find_sessions(full + b" " + full[:-5])
    assert found == Counter({(ACC, "123456789"): 1})


def test_a_longer_digit_run_is_not_read_as_a_shorter_nonce():
    buf = b"?accountId=" + ACC.encode() + b"&nonce=" + b"9" * 30 + b"\x00"
    assert not find_sessions(buf)


def test_the_session_key_never_reaches_the_logs(caplog):
    nonce = "987654321"
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"Suits": []})))
    caplog.set_level(logging.DEBUG)
    assert fetch_inventory(Session(account_id=ACC, nonce=nonce, hits=1), client) == {"Suits": []}
    assert "inventory.php" in caplog.text  # the request was logged...
    assert nonce not in caplog.text  # ...without the key
    assert "nonce=<hidden>" in caplog.text


def test_redaction_also_covers_other_loggers():
    from openwarframe.logsafe import redact

    assert redact("GET https://x/api/inventory.php?accountId=abc&nonce=42&x=1") == (
        "GET https://x/api/inventory.php?accountId=<hidden>&nonce=<hidden>&x=1"
    )


def _login_reply(account: str, nonce: str, gap: int = 700) -> bytes:
    """Shaped like the game's login reply since Update 45: the key and the account ID apart."""
    return (
        b'{"CountryCode":"US","ClientType":"STM","Nonce":'
        + nonce.encode()
        + b',"BuildLabel":"2026.12.11.09/x",'
        + b'"Flag":true,' * (gap // 12)
        + b'"HUB":"https://arbiter.warframe.com/api/","id":"'
        + account.encode()
        + b'","TwitchAuthToken":"t"}\x00'
    )


def test_find_sessions_reads_the_login_reply():
    assert find_sessions(b"junk" + _login_reply(ACC, "1234567890") + b"more") == Counter(
        {(ACC, "1234567890"): 1}
    )
    # two logins in memory: each key goes with its own account ID, the nearest one
    found = find_sessions(
        _login_reply(OTHER, "1111111111") + b"\x00" * 4000 + _login_reply(ACC, "2222222222")
    )
    assert found == Counter({(OTHER, "1111111111"): 1, (ACC, "2222222222"): 1})


def test_a_login_reply_cut_at_the_end_of_a_block_is_not_counted():
    whole = _login_reply(ACC, "1234567890")
    cut_in_key = whole[: whole.index(b"1234567890") + 5]  # no comma after the digits
    cut_before_id = whole[: whole.index(b'"id"') + 10]  # no closing quote on the ID
    assert not find_sessions(cut_in_key)
    assert not find_sessions(cut_before_id)
    assert not find_sessions(
        b'"Nonce":1234567890,' + b"x" * 10000 + b'"id":"' + ACC.encode() + b'"'
    )  # too far


def test_grab_tries_the_next_key_only_when_the_server_refuses(monkeypatch: pytest.MonkeyPatch):
    found = Counter({(ACC, "1111"): 2, (ACC, "2222"): 1})
    monkeypatch.setattr(sess, "find_game_pid", lambda: 4242)
    monkeypatch.setattr(sess, "scan_sessions", lambda pid: found)
    tried = []

    def fetch(session):
        tried.append(session.nonce)
        if session.nonce == "1111":
            raise sess.SessionRefused("Digital Extremes did not return your inventory (HTTP 403).")
        return INVENTORY

    monkeypatch.setattr(sess, "fetch_inventory", fetch)
    assert sess.grab_session(ACC) == (ACC, INVENTORY)
    assert tried == ["1111", "2222"]

    # a network failure is not the key's fault: no second request
    tried.clear()

    def offline(session):
        tried.append(session.nonce)
        raise SessionError("Digital Extremes did not return your inventory (timed out).")

    monkeypatch.setattr(sess, "fetch_inventory", offline)
    with pytest.raises(SessionError, match="timed out"):
        sess.grab_session(ACC)
    assert tried == ["1111"]


def test_fetch_inventory_marks_a_refusal():
    with pytest.raises(sess.SessionRefused):
        fetch_inventory(Session(ACC, "42", 1), _client(lambda request: httpx.Response(401)))
    with pytest.raises(SessionError) as err:
        fetch_inventory(Session(ACC, "42", 1), _client(lambda request: httpx.Response(503)))
    assert not isinstance(err.value, sess.SessionRefused)


@pytest.mark.skipif(sys.platform != "win32", reason="process reading is Windows only")
def test_scan_process_finds_a_login_reply_in_a_stand_in_process():
    # built from pieces so the script's own source text never holds the whole reply
    code = (
        "import sys,time\n"
        "q=chr(34)\n"
        "a=('{'+q+'Non'+'ce'+q+':'+'4455667788'+','+q+'X'+q+':1,'*60"
        "+q+'i'+'d'+q+':'+q+'0123456789abcdef'+'01234567'+q+'}')\n"
        "keep=[bytearray(a.encode()) for _ in range(2)]\n"
        "print('ready',flush=True)\n"
        "time.sleep(60)\n"
    )
    exe = getattr(sys, "_base_executable", None) or sys.executable
    proc = subprocess.Popen([exe, "-c", code], stdout=subprocess.PIPE, text=True)  # noqa: S603
    try:
        assert proc.stdout.readline().strip() == "ready"
        found = sess.scan_process(proc.pid, expected_account=ACC)
        assert found is not None and (found.account_id, found.nonce) == (ACC, "4455667788")
    finally:
        proc.kill()
        proc.wait()
