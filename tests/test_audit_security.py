"""Security audit fixes: log masking, refusal logging, price throttling, update sources."""

from __future__ import annotations

import logging
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from PIL import Image

from openwarframe import logsafe
from openwarframe.app import rewards, server, updater
from openwarframe.app.server import AppState, make_handler
from openwarframe.config import Settings
from test_updater import _client, _release

FAKE_ID = "0123456789abcdef01234567"  # not a real account


# --- F-26: logs and saved files keep ids and keys out ---------------------------------------


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("GET https://x/api/inventory.php?accountId=abc&nonce=42&x=1", ["abc", "42"]),
        ('{"nonce": 98765, "other": 1}', ["98765"]),
        ("{'nonce': '55'}", ["55"]),
        (f"profile ?playerId={FAKE_ID}", [FAKE_ID]),
        (f"signed in as {FAKE_ID} today", [FAKE_ID]),
    ],
)
def test_redact_masks_keys_and_ids(text, hidden):
    out = logsafe.redact(text)
    for value in hidden:
        assert value not in out


def test_redact_leaves_ordinary_text():
    assert logsafe.redact("nonces=4 noncename 12345") == "nonces=4 noncename 12345"


def test_tracebacks_are_masked(caplog):
    logger = logging.getLogger("openwarframe.test.redact")
    logger.addFilter(logsafe.RedactSecrets())
    caplog.set_level(logging.ERROR)
    try:
        raise RuntimeError(f"failed for ?accountId={FAKE_ID}&nonce=777")
    except RuntimeError:
        logger.exception("request failed")
    assert "777" not in caplog.text
    assert FAKE_ID not in caplog.text
    assert "request failed" in caplog.text


def test_saved_reward_log_is_masked(tmp_path: Path):
    from openwarframe.live.reward import save_recording

    folder = save_recording(
        tmp_path, Image.new("RGB", (4, 4)), None, log_tail=[f"Logged in {FAKE_ID}", "Mission start"]
    )
    text = (folder / "log.txt").read_text(encoding="utf-8")
    assert FAKE_ID not in text and "Mission start" in text


# --- F-28 and F-38: refused requests are logged, once a minute -------------------------------


@pytest.fixture
def app(tmp_path: Path):
    state = AppState(Settings(home=tmp_path))
    state.cache = {"meta": {"mr": 1}, "items": [], "relics": [], "blueprints": []}
    state.cache_fp = state._fingerprint()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    server._last_refusal.clear()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def _code(req: urllib.request.Request) -> int:
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as err:
        return err.code


@pytest.mark.parametrize(
    "path", ["/api/build?id=x", "/api/frame-build?id=x", "/api/howto?id=x", "/api/names?ids=x"]
)
def test_reads_from_other_sites_are_refused(app, path):
    assert _code(urllib.request.Request(app + path, headers={"Origin": "https://evil.example"})) == 403


def test_refusals_are_logged_but_not_flooded(app, caplog):
    caplog.set_level(logging.WARNING, logger="openwarframe.app.server")
    for _ in range(5):
        req = urllib.request.Request(
            app + "/api/inventory/clear", data=b"", method="POST", headers={"Origin": "https://evil.example"}
        )
        assert _code(req) == 403
    lines = [r for r in caplog.records if "refused" in r.getMessage()]
    assert len(lines) == 1
    assert "evil.example" in lines[0].getMessage()


def test_consent_changes_are_logged(tmp_path: Path, caplog):
    state = AppState(Settings(home=tmp_path))
    state.settings.extra["session_reader_ok"] = True
    caplog.set_level(logging.INFO, logger="openwarframe.app.server")
    state.forget_consent()
    assert any("consent" in r.getMessage() for r in caplog.records)


# --- F-31: price lookups wait between network requests ----------------------------------------


def test_price_lookups_are_spaced(monkeypatch, tmp_path: Path):
    from openwarframe.sources.static import market

    sleeps: list[float] = []
    monkeypatch.setattr(rewards.time, "sleep", sleeps.append)

    def fake_top_prices(client, slug):
        client.last_was_network = slug != "cached"
        return {"typical": 10.0}

    monkeypatch.setattr(market, "top_prices", fake_top_prices)
    out = rewards._price_map(["a", "b", "cached", "c"], tmp_path)
    assert set(out) == {"a", "b", "cached", "c"}
    # a gap before b (after a's request) and before cached; none after the cached answer
    assert sleeps == [rewards.PRICE_GAP, rewards.PRICE_GAP]


# --- F-04: updates come from this project's GitHub releases only -----------------------------


def test_download_refuses_files_from_elsewhere(tmp_path: Path):
    rel = _release()
    for asset in rel["assets"]:
        asset["browser_download_url"] = "https://evil.example/" + asset["name"]
    with pytest.raises(updater.UpdateError, match="not from OpenWarframe"):
        updater.download(rel, "installer", tmp_path / "dl", client=_client())


def test_download_refuses_redirects_away_from_github(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"Location": "https://evil.example" + request.url.path})
        return httpx.Response(200, text="whatever")

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    with pytest.raises(updater.UpdateError, match="somewhere other than GitHub"):
        updater.download(_release(), "installer", tmp_path / "dl", client=client)


def test_download_follows_redirects_to_github_storage(tmp_path: Path):
    import hashlib

    payload = b"new setup bytes"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "github.com":
            return httpx.Response(
                302, headers={"Location": "https://release-assets.githubusercontent.com" + request.url.path}
            )
        if request.url.path.endswith("SHA256SUMS.txt"):
            digest = hashlib.sha256(payload).hexdigest()
            return httpx.Response(200, text=f"{digest}  OpenWarframe-v9.9.9-windows-setup.exe\n")
        return httpx.Response(200, content=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    file = updater.download(_release(), "installer", tmp_path / "dl", client=client)
    assert file.read_bytes() == payload


# --- F-27: install and build tools are pinned ------------------------------------------------

ROOT = Path(__file__).parents[1]


def test_tool_versions_are_pinned():
    install = (ROOT / "packaging" / "install.ps1").read_text(encoding="utf-8")
    assert "astral.sh/uv/install.ps1" not in install
    assert "astral.sh/uv/$UvVersion/install.ps1" in install
    build = (ROOT / "packaging" / "build_installer.ps1").read_text(encoding="utf-8")
    assert "choco install innosetup --version" in build
    for wf in ("ci.yml", "release.yml"):
        text = (ROOT / ".github" / "workflows" / wf).read_text(encoding="utf-8")
        assert text.count("setup-uv@") == text.count('version: "0.')


# --- F-23: page scripts run only with the per-response nonce ---------------------------------


def _page_and_csp(url: str) -> tuple[str, str]:
    with urllib.request.urlopen(url) as r:
        return r.read().decode("utf-8"), r.headers["Content-Security-Policy"]


@pytest.mark.parametrize("path", ["/", "/mini"])
def test_page_scripts_need_the_nonce(app, path):
    import re

    page, csp = _page_and_csp(app + path)
    script_src = next(p for p in csp.split(";") if p.strip().startswith("script-src"))
    assert "unsafe-inline" not in script_src
    nonce = re.search(r"'nonce-([^']+)'", script_src).group(1)
    tags = re.findall(r"<script[^>]*>", page)
    assert tags and all(f'nonce="{nonce}"' in t for t in tags)
    assert not re.search(r"\son[a-z]+=", page.split("<script", 1)[0])  # no inline handlers in markup
    other, _ = _page_and_csp(app + path)
    assert re.search(r'nonce="([^"]+)"', other).group(1) != nonce  # a new nonce every time


def test_json_answers_allow_no_inline_script(app):
    with urllib.request.urlopen(app + "/api/ping") as r:
        assert "unsafe-inline" not in r.headers["Content-Security-Policy"].split("style-src")[0]


# --- F-24: changes need the launch token -----------------------------------------------------


def test_changes_need_the_launch_token(app):
    page, _ = _page_and_csp(app + "/")
    import re

    token = re.search(r'name="openwarframe-token" content="([^"]+)"', page).group(1)
    url = app + "/api/consent/forget"
    assert _code(urllib.request.Request(url, data=b"", method="POST")) == 403  # no Origin, no token
    bad = {"X-OpenWarframe-Token": "guess"}
    assert _code(urllib.request.Request(url, data=b"", method="POST", headers=bad)) == 403
    good = {"X-OpenWarframe-Token": token}
    assert _code(urllib.request.Request(url, data=b"", method="POST", headers=good)) == 200
    # the right token from another site is still refused
    foreign = {**good, "Origin": "https://evil.example"}
    assert _code(urllib.request.Request(url, data=b"", method="POST", headers=foreign)) == 403


def test_page_sends_the_token_with_changes():
    from openwarframe.app.server import page_source

    page = page_source("static/index.html")
    assert "X-OpenWarframe-Token" in page and 'meta[name="openwarframe-token"]' in page
    assert "X-OpenWarframe-Token" in page_source("static/mini.html")


def test_second_launch_raises_with_the_token(tmp_path: Path, monkeypatch):
    import json

    from openwarframe.app import window

    seen: dict = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"native": true}'

    def fake_urlopen(req, timeout=0):
        seen["token"] = req.get_header("X-openwarframe-token")
        return Resp()

    monkeypatch.setattr(window, "allow_other_process_to_focus", lambda: None)
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    settings = Settings(home=tmp_path)
    (tmp_path / "app.lock").write_text(json.dumps({"port": 1, "pid": 2, "token": "abc"}), encoding="utf-8")
    assert server._raise_running(1, settings) is True
    assert seen["token"] == "abc"
