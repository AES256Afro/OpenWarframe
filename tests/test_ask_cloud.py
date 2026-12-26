"""Cloud models in the Ask view: the player's API keys, the models they open, and the answers.

The providers are small fakes on free local ports. No network, and no real key.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import REAL_KEY_STORE
from openwarframe.app import ask as app_ask
from openwarframe.app.server import page_source
from openwarframe.ask import ChatError, cloud, keys
from openwarframe.ask.cloud import CloudModel
from openwarframe.cli import backup
from openwarframe.logsafe import MASK, redact
from test_app import server  # noqa: F401
from test_ask import LOADED, Fake, _ask, _sse, app, data, fakes  # noqa: F401
from test_codex_build import codex_path  # noqa: F401

RESPONSES = "/v1/responses"
KEYS = {
    "anthropic": "sk-ant-made-up-0123456789",
    "openai": "sk-proj-made-up-0123456789",
    "google": "AIzaMadeUp0123456789",
    "openrouter": "sk-or-v1-made-up-0123456789",
}
CLAUDE = {
    "id": "claude-opus-5-6",
    "display_name": "Claude Opus 5.6",
    "max_input_tokens": 1_000_000,
    "max_tokens": 128_000,
    "capabilities": {"effort": {"supported": True, "low": {"supported": True}}},
}
HAIKU = {
    "id": "claude-haiku-4-5-20251001",
    "display_name": "Claude Haiku 4.5",
    "max_input_tokens": 200_000,
    "max_tokens": 4000,
    "capabilities": {"effort": {"supported": False, "low": {"supported": False}}},
}


def _claude(*events: dict) -> list[str]:
    return [x for e in events for x in (f"event: {e['type']}", "data: " + json.dumps(e), "")]


def _start(model: str = "claude-opus-5-6") -> dict:
    return {"type": "message_start", "message": {"model": model, "usage": {"input_tokens": 1200}}}


def _say(text: str) -> dict:
    return {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}


def _answered(*texts: str, calls: list[dict] | None = None, **more) -> list[str]:
    """OpenAI's Responses stream: the pieces of one answer, and any lookups it requests."""
    said = {"type": "message", "id": "msg_1", "content": [{"type": "output_text", "text": "".join(texts)}]}
    done = {"model": "gpt-6-luna", "usage": {"input_tokens": 900, "output_tokens": 20}, **more}
    events = [
        {"type": "response.created", "response": {"model": done["model"]}},
        *({"type": "response.output_text.delta", "delta": t} for t in texts),
        *(
            {"type": "response.output_item.done", "item": i}
            for i in [*([said] if texts else []), *(calls or [])]
        ),
        {
            "type": "response.incomplete" if "incomplete_details" in more else "response.completed",
            "response": done,
        },
    ]
    return _claude(*events)


def _events(lines: list[str]) -> list[dict]:
    return [json.loads(x.removeprefix("data: ")) for x in lines if x.startswith("data: ")]


def _stop(reason: str = "end_turn") -> list[dict]:
    return [
        {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 34}},
        {"type": "message_stop"},
    ]


ROUTES = {
    "anthropic": {
        "/v1/models": {"data": [HAIKU, CLAUDE]},
        "/v1/messages": _claude(_start(), {"type": "ping"}, _say("Run "), _say("Olympus."), *_stop()),
    },
    "openai": {
        "/v1/models": {
            "data": [
                {"id": name, "created": n}
                for n, name in enumerate(
                    [
                        "gpt-3.5-turbo", "gpt-4", "gpt-4o", "gpt-4o-2024-08-06", "o3", "o3-pro", "gpt-6-luna",
                        "gpt-6.3-astra", "gpt-6-luna-2026-09-01", "gpt-5-codex", "gpt-4o-audio-preview",
                        "gpt-image-3", "gpt-realtime-2", "text-embedding-3-small", "whisper-1", "gpt-7-2027-01-01",
                    ]
                )
            ]
        },
        RESPONSES: _answered("Run ", "Olympus."),
    },
    "google": {
        "/v1beta/models": {
            "models": [
                {
                    "name": f"models/{name}",
                    "displayName": title,
                    "inputTokenLimit": 1_048_576,
                    "supportedGenerationMethods": can,
                    "thinking": True,
                }
                for name, title, can in (
                    ("gemini-4-carbon", "Gemini 4 Carbon", ["generateContent"]),
                    ("gemini-helium", "Gemini Helium", ["generateContent", "countTokens"]),
                    ("gemini-embedding-2", "Gemini Embedding 2", ["embedContent"]),
                    ("gemini-3-pro-image-preview", "Gemini 3 Pro Image", ["generateContent"]),
                    ("veo-4", "Veo 4", ["predictLongRunning"]),
                )
            ]
        },
        "/v1beta/openai/chat/completions": _sse("Run ", "Olympus."),
    },
    "openrouter": {
        "/api/v1/key": {"data": {"label": "test"}},
        "/api/v1/models": {
            "data": [
                {
                    "id": name,
                    "name": title,
                    "context_length": 200_000,
                    "architecture": {"output_modalities": out},
                    "pricing": {"prompt": price[0], "completion": price[1]},
                    **more,
                }
                for name, title, out, price, more in (
                    ("z/last", "Z: Last", ["text"], ("0", "0"), {}),
                    (
                        "a/first", "A: First", ["text"], ("0.000004", "0.00002"),
                        {"reasoning": {"mandatory": False, "supported_efforts": ["high", "none"]}},
                    ),
                    ("openrouter/auto", "Auto Router", ["text"], ("-1", "-1"), {}),
                    ("p/pictures", "P: Pictures", ["image", "text"], ("0", "0"), {}),
                )
            ]
        },
        "/api/v1/chat/completions": _sse("Run ", "Olympus."),
    },
}  # fmt: skip


@pytest.fixture
def providers(monkeypatch: pytest.MonkeyPatch):
    """A fake for each provider, in place of the real addresses."""
    started = {pid: Fake(dict(routes)) for pid, routes in ROUTES.items()}
    monkeypatch.setattr(
        cloud, "PROVIDERS", tuple(replace(p, base=started[p.id].base) for p in cloud.PROVIDERS)
    )
    monkeypatch.setattr(cloud, "_untuned", set())
    monkeypatch.setattr(cloud, "_toolless", set())
    yield started
    for f in started.values():
        f.close()


def _model(pid: str, **more) -> CloudModel:
    given = {"name": cloud.provider(pid).first or "a/first", "title": "Model M", "context": 200_000, **more}
    return CloudModel(cloud.provider(pid), **given)


MESSAGES = [{"role": "system", "content": "Facts"}, {"role": "user", "content": "What next?"}]


def _chat(model: CloudModel) -> list[tuple]:
    return list(cloud.stream_chat(model, KEYS[model.provider.id], MESSAGES, max_tokens=8192))


# -- where keys are kept -----------------------------------------------------------------------


def test_a_key_is_saved_replaced_and_removed(key_store):
    assert keys.load("Anthropic") is None
    keys.save("Anthropic", "first")
    keys.save("Anthropic", "second")
    keys.save("OpenAI", "other")
    assert keys.load("Anthropic") == "second"
    keys.remove("Anthropic")
    keys.remove("Anthropic")  # already gone
    assert keys.load("Anthropic") is None and keys.load("OpenAI") == "other"


@pytest.mark.host
@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="no system key store here")
def test_the_real_key_store_keeps_one_copy(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(keys, "_backend", REAL_KEY_STORE)
    owner = f"test {uuid.uuid4()}"
    store = REAL_KEY_STORE()
    try:
        assert keys.load(owner) is None
        keys.save(owner, "made-up-key-1")
        assert keys.load(owner) == "made-up-key-1"
        keys.save(owner, "made-up-key-2")
        assert keys.load(owner) == "made-up-key-2"
        if sys.platform == "win32":  # where keyring moves a replaced key to
            assert store._read_credential(f"{keys.USER}@OpenWarframe: {owner}") is None
    finally:
        keys.remove(owner)
    assert keys.load(owner) is None


def test_a_locked_key_store_is_explained_without_its_own_words(monkeypatch: pytest.MonkeyPatch, caplog):
    class Locked:
        def get_password(self, *a):
            raise RuntimeError("secret detail")

    monkeypatch.setattr(keys, "_backend", Locked)
    for act in (lambda: keys.load("OpenAI"), lambda: keys.save("OpenAI", "k"), lambda: keys.remove("OpenAI")):
        with pytest.raises(keys.KeyStoreError, match="The test key store did not let OpenWarframe"):
            act()
    assert "secret detail" not in caplog.text


def test_without_a_key_store_no_key_is_taken(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(keys, "_backend", lambda: None)
    assert keys.load("OpenAI") is None
    with pytest.raises(keys.KeyStoreError):
        keys.save("OpenAI", "k")


@pytest.mark.parametrize("key", [*KEYS.values(), "AQ.Ab8made-up_0123456789", "sk-proj-abc***********wxyz"])
def test_keys_never_reach_the_log(key):
    assert key not in redact(f"Incorrect API key provided: {key}.")
    assert redact(f"Authorization: Bearer {key}") == f"Authorization: Bearer {MASK}"


# -- which models a key opens ------------------------------------------------------------------


def test_providers_are_asked_over_https_and_every_step_has_a_link():
    for p in cloud.PROVIDERS:
        for url in (p.base, p.keys_url, p.prices_url, p.usage_url, p.billing_url, p.data_url):
            assert url.startswith("https://")


@pytest.mark.parametrize(
    ("pid", "names"),
    [
        ("anthropic", ["claude-opus-5-6", "claude-haiku-4-5-20251001"]),
        ("openai", ["gpt-6.3-astra", "gpt-7-2027-01-01", "gpt-6-luna", "o3", "gpt-4o"]),
        ("google", ["gemini-helium", "gemini-4-carbon"]),
        ("openrouter", ["a/first", "openrouter/auto", "z/last"]),
    ],
)
def test_only_chat_models_are_listed_the_first_choice_first(providers, pid, names):
    found = cloud.find_models(cloud.provider(pid), KEYS[pid])
    assert [m.name for m in found] == names
    for path, head in providers[pid].heads:
        assert KEYS[pid] not in path  # an address ends up in logs
        assert KEYS[pid] in " ".join(head.values())
    for other in providers:
        assert other == pid or not providers[other].heads


def test_openrouter_prices_are_shown(providers):
    found = cloud.find_models(cloud.provider("openrouter"), KEYS["openrouter"])
    assert [m.price for m in found] == ["$4.00 / $20.00 per 1M tokens", "price varies", "free"]


@pytest.mark.parametrize(
    ("pid", "path", "answer"),
    [
        ("anthropic", "/v1/models", (401, {"error": {"type": "authentication_error", "message": "invalid"}})),
        (
            "openai",
            "/v1/models",
            (401, {"error": {"code": "invalid_api_key", "message": f"Incorrect API key: {KEYS['openai']}"}}),
        ),
        ("google", "/v1beta/models", (400, {"error": {"code": 400, "message": "API key not valid."}})),
        ("openrouter", "/api/v1/key", (401, {"error": {"code": 401, "message": "User not found."}})),
    ],
)
def test_a_wrong_key_is_named_as_the_problem(providers, caplog, pid, path, answer):
    providers[pid].routes[path] = answer
    p = cloud.provider(pid)
    with caplog.at_level(logging.DEBUG), pytest.raises(ChatError, match="did not accept your API key") as e:
        cloud.find_models(p, KEYS[pid])
    assert e.value.link == (p.keys_url, f"Open your {p.label} API keys")
    assert KEYS[pid] not in caplog.text and KEYS[pid] not in str(e.value)


def test_a_key_is_not_sent_on_to_another_address(providers):
    elsewhere = Fake({"/v1/models": {"data": [CLAUDE]}, "/v1/messages": ROUTES["anthropic"]["/v1/messages"]})
    for path in ("/v1/models", "/v1/messages"):
        providers["anthropic"].routes[path] = (307, {}, {"Location": elsewhere.base + path})
    try:
        with pytest.raises(ChatError):
            cloud.find_models(cloud.provider("anthropic"), KEYS["anthropic"])
        with pytest.raises(ChatError):
            _chat(_model("anthropic"))
        assert len(providers["anthropic"].heads) == 2 and not elsewhere.heads
    finally:
        elsewhere.close()


def test_the_owner_of_a_key_is_told_by_how_it_starts():
    for pid, key in KEYS.items():
        assert cloud.whose_key(key).id == pid
    assert cloud.whose_key("something-else") is None


# -- answers -----------------------------------------------------------------------------------


def test_claude_gets_its_own_format(providers):
    model = next(m for m in cloud.find_models(cloud.provider("anthropic"), KEYS["anthropic"]))
    assert _chat(model) == [("text", "Run "), ("text", "Olympus."), ("usage", (1200, 34)), ("end", "stop")]
    path, body = providers["anthropic"].asked[-1]
    head = providers["anthropic"].heads[-1][1]
    assert path == "/v1/messages"
    assert body == {
        "model": "claude-opus-5-6",
        "stream": True,
        "max_tokens": 8192,
        "system": "Facts",
        "messages": [{"role": "user", "content": "What next?"}],
        "output_config": {"effort": "low"},
        "fallbacks": "default",
    }
    assert head["x-api-key"] == KEYS["anthropic"] and "authorization" not in head
    assert head["anthropic-version"] == "2026-10-21"
    assert head["anthropic-beta"] == "server-side-fallback-2026-07-01"


def test_an_older_claude_gets_no_settings_it_refuses(providers):
    model = cloud.find_models(cloud.provider("anthropic"), KEYS["anthropic"])[1]
    _chat(model)
    body, head = providers["anthropic"].asked[-1][1], providers["anthropic"].heads[-1][1]
    assert set(body) == {"model", "stream", "max_tokens", "system", "messages"}
    assert body["max_tokens"] == 4000  # all it can write
    assert "anthropic-beta" not in head


@pytest.mark.parametrize(
    ("pid", "path", "sent"),
    [
        (
            "google",
            "/v1beta/openai/chat/completions",
            {
                "max_completion_tokens": 8192,
                "stream_options": {"include_usage": True},
                "reasoning_effort": "low",
            },
        ),
        (
            "openrouter",
            "/api/v1/chat/completions",
            {"max_tokens": 8192, "reasoning": {"effort": "none"}},
        ),
    ],
)
def test_google_and_openrouter_get_the_openai_chat_format(providers, pid, path, sent):
    model = cloud.find_models(cloud.provider(pid), KEYS[pid])[0]
    usage = {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 20}}
    lines = _sse("Run ", "Olympus.")
    providers[pid].routes[path] = [
        ": OPENROUTER PROCESSING",
        "",
        *lines[:-2],
        "data: " + json.dumps(usage),
        *lines[-2:],
    ]
    assert _chat(model) == [("text", "Run "), ("text", "Olympus."), ("usage", (900, 20)), ("end", "stop")]
    assert providers[pid].asked[-1] == (
        path,
        {"model": model.name, "stream": True, "messages": MESSAGES, **sent},
    )
    assert providers[pid].heads[-1][1]["authorization"] == f"Bearer {KEYS[pid]}"


@pytest.mark.parametrize(
    ("reasoning", "sent"),
    [
        (None, {}),
        ({"mandatory": True}, {}),
        ({"mandatory": False}, {"reasoning": {"enabled": False}}),
        ({"mandatory": True, "supported_efforts": ["high", "low"]}, {"reasoning": {"effort": "low"}}),
        ({"mandatory": True, "supported_efforts": ["max", "high"]}, {}),
    ],
)
def test_reasoning_is_kept_short_where_openrouter_allows_it(reasoning, sent):
    assert cloud._openrouter_tuning({"reasoning": reasoning} if reasoning else {}) == sent


def test_openai_gets_its_responses_format(providers):
    model = next(m for m in cloud.find_models(cloud.provider("openai"), KEYS["openai"]) if "luna" in m.name)
    assert _chat(model) == [("text", "Run "), ("text", "Olympus."), ("usage", (900, 20)), ("end", "stop")]
    assert providers["openai"].asked[-1] == (
        RESPONSES,
        {
            "model": "gpt-6-luna",
            "stream": True,
            "instructions": MESSAGES[0]["content"],
            "input": MESSAGES[1:],
            "max_output_tokens": 8192,
            "store": False,
            "reasoning": {"effort": "low"},
        },
    )
    assert providers["openai"].heads[-1][1]["authorization"] == f"Bearer {KEYS['openai']}"


def test_settings_a_model_refuses_are_left_out_from_then_on(providers):
    good = ROUTES["openai"][RESPONSES]
    refusal = (400, {"error": {"param": "reasoning.effort", "message": "Unsupported parameter"}})
    providers["openai"].routes[RESPONSES] = lambda body: refusal if "reasoning" in body else good
    model = _model("openai", tuning={"reasoning": {"effort": "low"}})
    assert _chat(model)[-1] == ("end", "stop")
    assert ["reasoning" in b for _, b in providers["openai"].asked] == [True, False]
    _chat(model)
    assert ["reasoning" in b for _, b in providers["openai"].asked] == [True, False, False]


def test_a_request_that_is_wrong_either_way_is_sent_twice_at_most(providers):
    providers["openai"].routes[RESPONSES] = (400, {"error": {"message": "maximum context length exceeded"}})
    model = _model("openai", tuning={"reasoning": {"effort": "low"}})
    with pytest.raises(ChatError, match="too much text"):
        _chat(model)
    assert len(providers["openai"].asked) == 2 and not cloud._untuned


def test_a_refused_key_is_not_tried_again(providers):
    path = "/v1beta/openai/chat/completions"
    providers["google"].routes[path] = (
        400,
        [{"error": {"code": 400, "message": "Please pass a valid API key"}}],
    )
    with pytest.raises(ChatError, match="did not accept your API key"):
        _chat(_model("google", tuning={"reasoning_effort": "low"}))
    assert len(providers["google"].asked) == 1


def test_claude_reasoning_and_another_model_taking_over(providers):
    providers["anthropic"].routes["/v1/messages"] = _claude(
        _start(),
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        _say("Run "),
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": {"type": "fallback", "to": {"model": "claude-opus-4-8"}},
        },
        _say("Olympus."),
        *_stop("max_tokens"),
    )
    assert _chat(_model("anthropic")) == [
        ("thinking", ""),
        ("text", "Run "),
        ("by", "claude-opus-4-8"),
        ("text", "Olympus."),
        ("usage", (1200, 34)),
        ("end", "length"),
    ]


def test_a_dated_name_is_not_another_model():
    assert not cloud._another("claude-haiku-4-5-20251001", "claude-haiku-4-5")
    assert not cloud._another("", "gpt-6-luna")
    assert cloud._another("a/first", "openrouter/auto")


def test_what_claude_wrote_before_declining_is_dropped(providers):
    providers["anthropic"].routes["/v1/messages"] = _claude(_start(), _say("Mix"), *_stop("refusal"))
    got = []
    with pytest.raises(ChatError, match="declined to answer"):
        got.extend(cloud.stream_chat(_model("anthropic"), KEYS["anthropic"], MESSAGES, max_tokens=100))
    stream = cloud.stream_chat(_model("anthropic"), KEYS["anthropic"], MESSAGES, max_tokens=100)
    assert [next(stream), next(stream)] == [("text", "Mix"), ("reset", "")]


@pytest.mark.parametrize(
    ("pid", "path", "lines", "says"),
    [
        ("anthropic", "/v1/messages", _claude(_start(), _say("Run ")), "stopped in the middle"),
        (
            "anthropic",
            "/v1/messages",
            _claude(
                _start(), {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
            ),
            "is overloaded",
        ),
        ("openai", RESPONSES, _answered("Run ")[:6], "stopped in the middle"),
        (
            "openai",
            RESPONSES,
            _answered("Run ", incomplete_details={"reason": "content_filter"}),
            "declined to answer",
        ),
        (
            "openai",
            RESPONSES,
            _claude({"type": "response.refusal.delta", "delta": "I can't"}, *_events(_answered())),
            "declined to answer",
        ),
        (
            "openai",
            RESPONSES,
            _claude(
                {"type": "response.failed", "response": {"error": {"code": "server_error", "message": "x"}}}
            ),
            "OpenAI",
        ),
        ("google", "/v1beta/openai/chat/completions", _sse("Run ")[:2], "stopped in the middle"),
        (
            "google",
            "/v1beta/openai/chat/completions",
            _sse("Run ", reason="content_filter"),
            "stopped the answer",
        ),
        (
            "openrouter",
            "/api/v1/chat/completions",
            ["data: " + json.dumps({"error": {"code": 429, "message": "slow down"}, "choices": []}), ""],
            "reached a limit",
        ),
    ],
)
def test_a_stream_that_fails_is_explained(providers, pid, path, lines, says):
    providers[pid].routes[path] = lines
    with pytest.raises(ChatError, match=says):
        _chat(_model(pid))


@pytest.mark.parametrize(
    ("status", "error", "says", "link"),
    [
        (402, {"type": "billing_error", "message": "x"}, "no credit left", "billing"),
        (400, {"type": "invalid_request_error", "message": "Your credit balance is too low"}, "no credit left", "billing"),
        (429, {"code": "insufficient_quota", "message": "x"}, "no credit left", "billing"),
        (429, {"type": "rate_limit_error", "message": "x"}, "reached a limit", "usage"),
        (403, {"type": "permission_error", "message": "x"}, "without restrictions", "API keys"),
        (404, {"type": "not_found_error", "message": "x"}, "does not offer Model M", None),
        (413, {"type": "request_too_large", "message": "x"}, "too much text", None),
        (529, {"type": "overloaded_error", "message": "x"}, "is overloaded", None),
        (400, {"type": "invalid_request_error", "message": "x"}, r"could not answer \(400\)", None),
    ],
)  # fmt: skip
def test_refusals_say_what_to_do(providers, status, error, says, link):
    providers["anthropic"].routes["/v1/messages"] = (status, {"type": "error", "error": error})
    with pytest.raises(ChatError, match=says) as e:
        _chat(_model("anthropic"))
    assert (link in e.value.link[1]) if link else e.value.link is None


def test_no_connection_is_explained(providers):
    providers["openai"].close()
    with pytest.raises(ChatError, match="Could not reach OpenAI"):
        _chat(_model("openai"))


# -- the app's routes --------------------------------------------------------------------------


def _send(base: str, state, path: str, body: dict | None = None, **head):
    if body is not None and "token" not in head:
        head["X-OpenWarframe-Token"] = state.token
    head.pop("token", None)
    raw = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=raw, headers=head)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def _save(app, pid: str, key: str | None = None):  # noqa: F811
    return _send(*app, "/api/ask/key", {"provider": pid, "key": key or KEYS[pid]})


def _row(d: dict, pid: str) -> dict:
    return next(p for p in d["providers"] if p["id"] == pid)


def test_a_saved_key_stays_out_of_the_page_the_files_and_the_log(app, providers, key_store, caplog, tmp_path):  # noqa: F811
    with caplog.at_level(logging.DEBUG):
        code, d = _save(app, "anthropic")
        _, seen = _send(*app, "/api/ask/cloud")
        _ask(*app, "What next?", model="cloud|anthropic|claude-opus-5-6")
    key = KEYS["anthropic"]
    assert code == 200 and d["first"] == "cloud|anthropic|claude-opus-5-6"
    assert d["place"] == "the test key store"
    assert _row(seen, "anthropic")["has_key"] and not _row(seen, "openai")["has_key"]
    assert [m["title"] for m in _row(seen, "anthropic")["models"]] == ["Claude Opus 5.6", "Claude Haiku 4.5"]
    assert key_store.kept == {("OpenWarframe: Anthropic", "API key"): key}
    assert key not in json.dumps([d, seen]) and key not in caplog.text
    home = app[1].settings.home
    assert not [p for p in home.rglob("*") if p.is_file() and key.encode() in p.read_bytes()]
    backup(out=tmp_path / "b.zip")
    with zipfile.ZipFile(tmp_path / "b.zip") as z:
        assert not [n for n in z.namelist() if key.encode() in z.read(n)]


def test_a_key_is_checked_before_it_is_saved(app, providers, key_store):  # noqa: F811
    providers["openai"].routes["/v1/models"] = (401, {"error": {"message": "no"}})
    code, d = _save(app, "openai")
    assert code == 400 and "did not accept your API key" in d["error"]
    providers["google"].close()
    code, d = _save(app, "google")
    assert code == 400 and d["error"].startswith("Could not reach Google.")
    assert not key_store.kept


@pytest.mark.parametrize(
    ("pid", "key", "says"),
    [
        ("openai", KEYS["anthropic"], "looks like a key for Anthropic"),
        ("anthropic", KEYS["openai"], "looks like a key for OpenAI"),
        ("openai", "sk-two words here", "does not look like an API key"),
        ("openai", "sk-ключ-0123456789", "does not look like an API key"),
        ("openai", "sk-" + "a" * 600, "does not look like an API key"),
        ("openai", " ", "Paste your API key first"),
        ("nobody", "sk-0123456789", "Choose a service first"),
    ],
)
def test_a_mistyped_key_goes_nowhere(app, providers, key_store, pid, key, says):  # noqa: F811
    code, d = _save(app, pid, key)
    assert code == 400 and says in d["error"]
    assert not key_store.kept and not any(f.heads for f in providers.values())


def test_a_removed_key_is_gone(app, providers, key_store):  # noqa: F811
    _save(app, "openai")
    _save(app, "anthropic")
    code, d = _send(*app, "/api/ask/key", {"provider": "openai", "remove": True})
    assert code == 200 and not _row(d, "openai")["has_key"] and _row(d, "openai")["models"] == []
    assert list(key_store.kept) == [("OpenWarframe: Anthropic", "API key")]
    asked = len(providers["openai"].asked)
    with pytest.raises(urllib.error.HTTPError):
        _ask(*app, "What next?", model="cloud|openai|gpt-6-luna")
    assert len(providers["openai"].asked) == asked


def test_a_key_that_could_not_be_replaced_is_not_used_from_memory(app, providers, key_store, monkeypatch):  # noqa: F811
    _save(app, "openai")

    def full(*a):
        raise OSError("no room")

    monkeypatch.setattr(key_store, "set_password", full)
    code, d = _save(app, "openai", "sk-proj-another-0123456789")
    assert code == 400 and "did not let OpenWarframe save the key" in d["error"]
    assert not _row(_send(*app, "/api/ask/cloud")[1], "openai")["has_key"]


def test_only_the_apps_own_page_can_change_or_list_keys(app, providers, key_store):  # noqa: F811
    body = {"provider": "openai", "key": KEYS["openai"]}
    assert _send(*app, "/api/ask/key", body, token=None)[0] == 403
    assert _send(*app, "/api/ask/key", body, Origin="https://example.com")[0] == 403
    assert _send(*app, "/api/ask/cloud", Origin="https://example.com")[0] == 403
    assert not key_store.kept and not providers["openai"].heads


def test_providers_without_a_key_are_never_contacted(app, providers):  # noqa: F811
    _, d = _send(*app, "/api/ask/cloud")
    assert [p["has_key"] for p in d["providers"]] == [False] * 4
    assert not any(f.heads for f in providers.values())


def test_model_lists_are_kept_and_one_dead_provider_does_not_hide_the_others(app, providers):  # noqa: F811
    _save(app, "openai")
    _save(app, "anthropic")
    before = len(providers["openai"].heads)
    _send(*app, "/api/ask/cloud")
    assert len(providers["openai"].heads) == before
    app_ask.ask_for(app[1]).cloud.lists.clear()
    providers["openai"].close()
    _, d = _send(*app, "/api/ask/cloud")
    assert _row(d, "openai")["error"].startswith("Could not reach OpenAI.") and _row(d, "openai")["has_key"]
    assert _row(d, "anthropic")["models"]


def test_an_unreadable_key_store_still_leaves_the_page_working(app, providers, monkeypatch):  # noqa: F811
    def locked(owner):
        raise keys.KeyStoreError("The Keychain did not let OpenWarframe read the key.")

    monkeypatch.setattr(keys, "load", locked)
    code, d = _send(*app, "/api/ask/cloud")
    assert code == 200 and "Keychain" in d["error"] and len(d["providers"]) == 4


def test_an_answer_from_a_cloud_model(app, providers, fakes):  # noqa: F811
    (local_one,) = fakes(lmstudio=LOADED)
    app[1].cache["meta"].update(player="SomePlayer", account_id="0123456789abcdef01234567")
    _save(app, "anthropic")
    got = _ask(
        *app,
        "What should I do next?",
        model="cloud|anthropic|claude-opus-5-6",
        history=[{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}],
    )
    assert (
        got[0]["model"] == "Claude Opus 5.6" and got[0]["server"] == "Anthropic" and got[0]["cloud"] is True
    )
    assert "".join(e.get("text", "") for e in got) == "Run Olympus."
    assert got[-1] == {"done": True, "cut": False, "tokens": [1200, 34]}
    body = providers["anthropic"].asked[-1][1]
    assert got[0]["facts"] in body["system"]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert "SomePlayer" not in json.dumps(body) and "0123456789abcdef01234567" not in json.dumps(body)
    assert not local_one.asked


def test_a_question_never_goes_to_a_cloud_model_nobody_chose(app, providers, fakes):  # noqa: F811
    fakes(lmstudio={})  # nothing on this port looks like LM Studio
    _save(app, "anthropic")
    for wanted in ("", "lmstudio|1234|gone"):
        with pytest.raises(urllib.error.HTTPError) as e:
            _ask(*app, "What next?", model=wanted)
        assert "No local model server" in json.load(e.value)["error"]
    assert not providers["anthropic"].asked


def test_a_missing_cloud_model_is_not_replaced(app, providers, fakes):  # noqa: F811
    (local_one,) = fakes(lmstudio=LOADED)
    _save(app, "anthropic")
    for wanted in ("cloud|anthropic|claude-gone", "cloud|openai|gpt-6-luna", "cloud|"):
        with pytest.raises(urllib.error.HTTPError) as e:
            _ask(*app, "What next?", model=wanted)
        assert "not available any more" in json.load(e.value)["error"]
    assert not providers["anthropic"].asked and not local_one.asked


def test_a_failed_answer_carries_the_link_that_helps(app, providers):  # noqa: F811
    _save(app, "openai")
    providers["openai"].routes[RESPONSES] = (429, {"error": {"code": "insufficient_quota", "message": "x"}})
    got = _ask(*app, "What next?", model="cloud|openai|gpt-6-luna")
    assert "no credit left" in got[-1]["error"]
    assert got[-1]["link"] == [cloud.provider("openai").billing_url, "Open your OpenAI billing page"]


def test_the_model_that_really_answered_is_named(app, providers):  # noqa: F811
    providers["anthropic"].routes["/v1/messages"] = _claude(_start("claude-opus-4-8"), _say("Yes."), *_stop())
    _save(app, "anthropic")
    got = _ask(*app, "What next?", model="cloud|anthropic|claude-opus-5-6")
    assert {
        "note": "Claude Opus 5.6 declined this question, so Anthropic had claude-opus-4-8 answer it."
    } in got


def test_a_cloud_question_is_kept_small(app, providers):  # noqa: F811
    _save(app, "anthropic")
    long = [{"role": r, "content": "word " * 3000} for r in ("user", "assistant") * 4]
    _ask(*app, "What next?", model="cloud|anthropic|claude-opus-5-6", history=long)
    sent = providers["anthropic"].asked[-1][1]
    assert len(json.dumps(sent)) < app_ask.CLOUD_CONTEXT * 3


# -- the page ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("chosen", "loaded", "listed", "used"),
    [
        ("", ["a"], True, "a"),
        ("", [], True, None),  # a saved key alone does not pick a cloud model
        ("lmstudio|1|gone", [], True, None),
        ("cloud|openai|x", ["a"], True, "cloud|openai|x"),
        ("cloud|openai|x", [], True, "cloud|openai|x"),
        ("cloud|openai|x", ["a"], False, None),  # still looking: no jump to the local model first
        ("cloud|openai|gone", ["a"], True, "a"),
    ],
)
def test_the_page_uses_a_cloud_model_only_when_it_was_chosen(tmp_path: Path, chosen, loaded, listed, used):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    page = page_source()
    funcs = page[page.index("function askProviders(") : page.index("function askChoose(")]
    state = {
        "status": {"models": [{"id": i} for i in loaded]},
        "cloud": {"providers": [{"id": "openai", "models": [{"id": "cloud|openai|x"}]}]} if listed else None,
    }
    js = tmp_path / "pick.js"
    js.write_text(
        f"var ASK={json.dumps(state)}, PREFS={json.dumps({'settings': {'ask_model': chosen}})};\n{funcs}\n"
        "console.log(JSON.stringify((askModel()||{id:null}).id));",
        encoding="utf-8",
    )
    r = subprocess.run([node, str(js)], capture_output=True, text=True, check=True, encoding="utf-8")  # noqa: S603
    assert json.loads(r.stdout) == used
