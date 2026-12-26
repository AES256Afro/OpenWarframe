"""The Ask view: finding a loaded local model, the facts it is given, and the streamed answer.

The model servers are small fakes on free local ports. No network, no real model.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from openwarframe.app import ask as app_ask
from openwarframe.app.data import build_app_data
from openwarframe.app.server import page_source
from openwarframe.ask import ChatError, LocalModel, NameIndex, build_facts, find_servers, local, stream_chat
from openwarframe.ask.facts import SECTIONS, estimate_tokens
from openwarframe.codex import Codex
from openwarframe.inventory import parse_inventory
from test_app import INVENTORY, server  # noqa: F401
from test_codex_build import RELIC, RHINO, codex_path  # noqa: F401
from test_guide import _report

NOW = datetime(2026, 12, 26, 6, 0, tzinfo=UTC)


# -- fake model servers ------------------------------------------------------------------------


class Fake:
    """Answers from ``routes``: path -> a JSON value, (status, value) or (status, value, headers), a
    list of raw lines, or a function that takes the request's body and returns one of those."""

    def __init__(self, routes: dict) -> None:
        self.routes = routes
        self.asked: list[tuple[str, dict]] = []  # POSTs: (path, body)
        self.heads: list[tuple[str, dict]] = []  # every request: (path with query, headers)
        self.gap = 0.0  # seconds before each line of a stream
        self.closed_early = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self, body=None):
                fake.heads.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                got = fake.routes.get(self.path.split("?", 1)[0], (404, {}))
                if callable(got):
                    got = got(body)
                if isinstance(got, list):
                    self.send_response(200)
                    self.end_headers()
                    try:
                        for line in got:
                            time.sleep(fake.gap)
                            self.wfile.write(line.encode() + b"\n")
                    except OSError:
                        fake.closed_early.set()
                    return
                code, value, *more = got if isinstance(got, tuple) else (200, got)
                body = value.encode() if isinstance(value, str) else json.dumps(value).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                for name, text in (more[0] if more else {}).items():
                    self.send_header(name, text)
                self.end_headers()
                self.wfile.write(body)

            do_GET = _answer  # noqa: N815

            def do_POST(self):  # noqa: N802
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.asked.append((self.path, json.loads(raw or b"{}")))
                self._answer(fake.asked[-1][1])

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.port = self.http.server_port
        threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True).start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch):
    """Start fakes and make them the only servers looked for: fakes(lmstudio={...}, ollama={...})."""
    started: list[Fake] = []
    kinds = {
        "lmstudio": ("LM Studio", local._lmstudio),
        "ollama": ("Ollama", local._ollama),
        "llamacpp": ("llama.cpp", local._llamacpp),
    }

    def start(**routes) -> list[Fake]:
        entries = []
        for kind, r in routes.items():
            f = Fake(r)
            started.append(f)
            entries.append((kind, kinds[kind][0], f.port, kinds[kind][1]))
        monkeypatch.setattr(local, "SERVERS", tuple(entries))
        return started

    monkeypatch.setattr(local, "SERVERS", ())
    yield start
    for f in started:
        f.close()


def _lm(key: str, *instances: tuple[str, int], kind: str = "llm") -> dict:
    return {
        "type": kind,
        "key": key,
        "display_name": key.title(),
        "loaded_instances": [{"id": i, "config": {"context_length": c}} for i, c in instances],
        "max_context_length": 131072,
    }


def _sse(*parts: dict | str, reason: str = "stop") -> list[str]:
    out = [
        "data: "
        + json.dumps(
            {"choices": [{"delta": p if isinstance(p, dict) else {"content": p}, "finish_reason": None}]}
        )
        for p in parts
    ]
    out.append("data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": reason}]}))
    return [x for line in [*out, "data: [DONE]"] for x in (line, "")]


CHAT = "/v1/chat/completions"
LOADED = {"/api/v1/models": {"models": [_lm("qwen", ("qwen", 8192))]}, CHAT: _sse("Run ", "Olympus.")}


def _model(f: Fake, kind: str = "lmstudio", context: int | None = 8192) -> LocalModel:
    return LocalModel(kind, "LM Studio" if kind == "lmstudio" else "Ollama", f.base, "m", "Model M", context)


# -- finding a loaded model --------------------------------------------------------------------


def test_only_loaded_chat_models_are_found(fakes):
    fakes(
        lmstudio={
            "/api/v1/models": {
                "models": [
                    _lm("on-disk"),
                    _lm("qwen", ("qwen", 8192), ("qwen:2", 4096)),
                    _lm("nomic", ("nomic", 2048), kind="embedding"),
                ]
            }
        }
    )
    [s] = find_servers()
    assert [(m.name, m.title, m.context) for m in s.models] == [
        ("qwen", "Qwen", 8192),
        ("qwen:2", "Qwen", 4096),
    ]
    assert len({m.id for m in s.models}) == 2


def test_older_lm_studio_uses_its_older_list(fakes):
    rows = [
        {"id": "org/a", "type": "llm", "state": "not-loaded", "max_context_length": 32768},
        {"id": "org/b", "type": "vlm", "state": "loaded", "max_context_length": 32768},
        {"id": "e", "type": "embeddings", "state": "loaded"},
    ]
    fakes(lmstudio={"/api/v0/models": {"data": rows}})
    [s] = find_servers()
    # the model's maximum is not what it was loaded with, so the size stays unknown
    assert [(m.name, m.title, m.context) for m in s.models] == [("org/b", "b", None)]


def test_a_server_that_wants_a_key_says_so(fakes):
    fakes(lmstudio={"/api/v1/models": (401, {"error": "token"})})
    [s] = find_servers()
    assert s.needs_key and not s.models


def test_ollama_skips_embedding_models(fakes):
    rows = [{"model": "llama3.2:3b", "context_length": 4096}, {"model": "nomic-embed-text"}]
    [f] = fakes(ollama={"/api/ps": {"models": rows}, "/api/show": {"capabilities": ["completion", "tools"]}})
    assert [m.name for m in find_servers()[0].models] == ["llama3.2:3b", "nomic-embed-text"]
    f.routes["/api/show"] = {"capabilities": ["embedding"]}
    assert find_servers()[0].models == []


def test_ollama_cloud_models_are_not_used(fakes):
    show = {"capabilities": ["completion"], "remote_host": "https://ollama.com:443", "remote_model": "big"}
    fakes(ollama={"/api/ps": {"models": [{"model": "big-cloud"}]}, "/api/show": show})
    assert find_servers()[0].models == []


def test_llama_cpp_reads_the_context_and_skips_unloaded_models(fakes):
    rows = [
        {"id": "C:\\models\\Llama-3.gguf", "owned_by": "llamacpp"},
        {"id": "other", "owned_by": "llamacpp", "status": {"value": "unloaded"}},
        {"id": "speech", "owned_by": "llamacpp", "architecture": {"output_modalities": ["audio"]}},
    ]
    fakes(
        llamacpp={"/v1/models": {"data": rows}, "/props": {"default_generation_settings": {"n_ctx": 16384}}}
    )
    [m] = find_servers()[0].models
    assert (m.title, m.context) == ("Llama-3", 16384)


@pytest.mark.parametrize("answer", ["<html>hello</html>", {"data": [{"id": "x", "owned_by": "me"}]}, [], {}])
def test_another_program_on_the_port_is_ignored(fakes, answer):
    routes = {p: answer for p in ("/api/v1/models", "/api/v0/models", "/api/ps", "/v1/models")}
    if answer == {}:
        routes = {}
    started = fakes(lmstudio=dict(routes), ollama=dict(routes), llamacpp=dict(routes))
    assert find_servers() == []
    assert all(not f.asked for f in started)  # nothing was posted to it


def test_nothing_running_is_an_empty_list(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(local, "SERVERS", (("ollama", "Ollama", 1, local._ollama),))
    assert find_servers() == []


def test_only_this_computer_is_asked(monkeypatch: pytest.MonkeyPatch):
    assert local.HOST == "127.0.0.1"
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    with local._client(1.0) as c:
        assert not c._mounts and c.trust_env is False


# -- the chat stream ---------------------------------------------------------------------------


def _said(pieces) -> str:
    text = ""
    for kind, part in pieces:
        text = "" if kind == "reset" else text + part * (kind == "text")
    return text


def test_openai_style_stream(fakes):
    [f] = fakes(lmstudio={CHAT: _sse({"role": "assistant"}, {"reasoning_content": "hm"}, "Run ", "Olympus.")})
    out = list(stream_chat(_model(f), [{"role": "user", "content": "q"}], max_tokens=99))
    assert _said(out) == "Run Olympus." and ("thinking", "") in out and out[-1] == ("end", "stop")
    path, body = f.asked[0]
    assert path == CHAT and body["model"] == "m" and body["max_tokens"] == 99 and body["stream"] is True


def test_reasoning_is_turned_off_only_where_the_server_allows_it(fakes):
    def reasons(*modes: str) -> dict:
        return {"reasoning": {"allowed_options": list(modes), "default": "on"}}

    rows = [
        _lm("gemma", ("gemma", 8192)) | {"capabilities": reasons("off", "on")},
        _lm("deepseek", ("deepseek", 8192)) | {"capabilities": reasons("on")},
        _lm("plain", ("plain", 8192)),
    ]
    [lm, _] = fakes(
        lmstudio={"/api/v1/models": {"models": rows}, CHAT: _sse("ok")},
        ollama={
            "/api/ps": {"models": [{"model": "qwen"}]},
            "/api/show": {"capabilities": ["completion", "thinking"]},
        },
    )
    studio, ollama = find_servers()
    for m in studio.models:
        list(stream_chat(m, [], max_tokens=9))
    assert [body.get("reasoning_effort") for _, body in lm.asked] == ["none", None, None]
    [qwen] = ollama.models
    assert local._request(qwen, [], 9)[1]["think"] is False
    assert "think" not in local._request(replace(qwen, reasoning_off=False), [], 9)[1]


def test_ollama_keeps_the_context_the_model_was_loaded_with(fakes):
    lines = [
        json.dumps({"message": {"thinking": "hm"}, "done": False}),
        json.dumps({"message": {"content": "Crack Meso V7."}, "done": False}),
        json.dumps({"message": {"content": ""}, "done": True, "done_reason": "length"}),
    ]
    [f] = fakes(ollama={"/api/chat": lines})
    out = list(stream_chat(_model(f, "ollama", 16384), [], max_tokens=50))
    assert _said(out) == "Crack Meso V7." and out[-1] == ("end", "length")
    assert f.asked[0][1]["options"] == {"num_predict": 50, "temperature": local.TEMPERATURE, "num_ctx": 16384}


@pytest.mark.parametrize(
    ("route", "says"),
    [
        ((400, {"error": {"message": "tokens to keep exceed the context length"}}), "larger context length"),
        ((400, {"error": "No models loaded."}), "still loaded"),
        ((401, {}), "API key"),
        (["data: " + json.dumps({"error": {"message": "boom"}})], "still loaded"),
        (_sse("half")[:2], "stopped in the middle"),
    ],
)
def test_failures_are_explained(fakes, route, says):
    [f] = fakes(lmstudio={CHAT: route})
    with pytest.raises(ChatError, match=says):
        list(stream_chat(_model(f), [], max_tokens=5))


def test_written_out_reasoning_is_left_out():
    def run(*parts: str) -> str:
        f = local.ThinkFilter()
        return _said([x for p in parts for x in f.feed(p)] + f.flush())

    assert run("<think>first I", " look</think>\n\nRun it.") == "Run it."
    assert run("<th", "ink>a <b> c</th", "ink>Run", " it.") == "Run it."
    assert run("a plan without an opening tag</thi", "nk>Run it.") == "Run it."
    assert run("a < b and <the rest>") == "a < b and <the rest>"
    assert run("<think>never ends") == ""


# -- the facts ---------------------------------------------------------------------------------


@pytest.fixture
def data(codex_path: Path) -> dict:  # noqa: F811
    with Codex(codex_path) as cx:
        return build_app_data(_report(), cx, parse_inventory(INVENTORY))


def test_names_in_a_question():
    ix = NameIndex(
        [
            ("rhino", "Rhino", "Warframe"),
            ("rhinop", "Rhino Prime", "Warframe"),
            ("cell", "Orokin Cell", "Resource"),
            ("forma", "Forma", "Resource"),
            ("war", "War", "Melee"),
            ("flow", "Flow", "Mod"),
            ("sticker", "Next", "Cosmetic"),
        ],
        relics=[{"id": "axi", "name": "Axi A22"}],
    )
    assert ix.find("how do i get rhino prime?") == (["rhinop"], "how do i get")
    assert ix.find("Orokin Cells or forma")[0] == ["cell", "forma"]
    assert ix.find("what is in axi a22")[0] == ["axi"]
    # everyday words need their capital letter, and not only because they start the sentence
    assert ix.find("what should I do next in the war, flow")[0] == []
    assert ix.find("Flow or War?")[0] == ["war"] and ix.find("where is Flow")[0] == ["flow"]


def test_facts_fit_the_room_in_whole_lines(data):
    whole = build_facts(data, "what should I do next?", budget=5000, now=NOW)
    lines = set(whole.text.splitlines())
    for budget in range(150, 900, 10):
        f = build_facts(data, "what should I do next?", budget=budget, now=NOW)
        assert estimate_tokens(f.text) <= budget
        extra = [x for x in f.text.splitlines() if x not in lines and "more in the app" not in x]
        assert not extra, extra
        assert f.used[0] == "Your account"
    assert build_facts(data, "next", budget=150, now=NOW).left_out


def test_a_named_item_comes_with_its_sources(data):
    how = {
        "id": RHINO,
        "name": "Rhino Prime",
        "notes": ["A note."],
        "sources": [{"where": "Lith R2", "detail": "Rare · 2.0% intact", "vaulted": True, "owned": 3}],
        "parts": [],
    }
    f = build_facts(data, "how do I get", budget=2000, named=[(RHINO, how)], now=NOW)
    assert "Lith R2 (Rare: 2.0% intact, vaulted, you have 3)" in f.text and "Note: A note." in f.text
    assert len(f.used) == 2  # the account and the item: nothing to distract from it


def test_an_item_you_are_building_shows_only_what_is_missing(data):
    crack = [
        {"relic": r, "have": n, "rarity": "Rare", "intact": 2.0, "radiant": 10.0}
        for r, n in (("Lith A8", 3), ("Neo A1", 1))
    ]
    piece = {"name": "Receiver", "short": 2, "have": 0, "need": 2, "crack": crack}
    card = {
        "id": RHINO,
        "name": "Rhino Prime",
        "category": "Warframe",
        "missing": 1,
        "total": 4,
        "pieces": [piece],
        "doable": True,
    }
    data["farm"]["finish"] = [card]
    how = {"name": "Rhino Prime", "sources": [{"where": "Meso A7", "detail": "Rare"}], "parts": []}
    how["notes"] = ["Every relic is vaulted: trade for it."]
    text = build_facts(data, "how do I get", budget=2000, named=[(RHINO, how)], now=NOW).text
    assert "Receiver (need 2, have 0): open one of your 3 Lith A8 relics (Rare" in text
    assert "or your one Neo A1 relic (Rare" in text
    assert "Meso A7" not in text and "Access:" not in text and "Note:" not in text
    del piece["crack"]  # nothing says how to get it, so the note is all there is
    text = build_facts(data, "how do I get", budget=2000, named=[(RHINO, how)], now=NOW).text
    assert "source unknown" in text and "Note: Every relic is vaulted" in text


def test_a_mastery_rank_is_a_need_only_when_the_player_is_below_it(data):
    item = data["items"][0]
    for mr, said in ((data["meta"]["mr"], False), (data["meta"]["mr"] + 1, True)):
        item["mr"] = mr
        text = build_facts(data, "", budget=2000, named=[(item["id"], None)], now=NOW).text
        assert item["name"] in text and (f"needs Mastery Rank {mr} and you are {mr - 1}" in text) is said


def test_a_named_relic_lists_what_it_holds(data):
    f = build_facts(data, "what is in", budget=2000, named=[(RELIC, None)], now=NOW)
    assert "Lith R2 relic: vaulted, no longer drops, you have 3." in f.text
    assert "Rhino Prime Chassis" in f.text


def test_facts_without_an_inventory_say_what_is_unknown(codex_path: Path):  # noqa: F811
    with Codex(codex_path) as cx:
        d = build_app_data(_report(), cx, None)
    text = build_facts(d, "next", budget=3000, now=NOW).text
    assert "No inventory is loaded" in text and "None" not in text


def test_live_facts_and_player_details(data):
    live = {
        "baro": {
            "here": True,
            "where": "Kronia Relay (Saturn)",
            "hours_left": 5.5,
            "stock": [{"name": "Prisma Lenz", "ducats": 575, "for_mastery": True}],
        },
        "fissures": [],
        "invasions": [],
    }
    text = build_facts(data, "anything at baro?", budget=2000, live=live, now=NOW).text
    assert "Prisma Lenz (575 ducats)" in text and text.index("## Live now") < text.index("## Easy wins")
    # the model has no use for who the player is
    data["meta"]["player"] = "SomePlayer"
    assert "SomePlayer" not in build_facts(data, "next", budget=5000, now=NOW).text


def test_every_section_pattern_compiles():
    for _, pattern, full, brief in SECTIONS:
        re.compile(pattern)
        assert full >= brief > 0


# -- the endpoint ------------------------------------------------------------------------------


def _post(base: str, state, body: dict, token: bool = True):
    head = {"X-OpenWarframe-Token": state.token} if token else {}
    req = urllib.request.Request(
        base + "/api/ask", data=json.dumps(body).encode(), method="POST", headers=head
    )
    return urllib.request.urlopen(req, timeout=20)


def _ask(base: str, state, question: str, **more) -> list[dict]:
    with _post(base, state, {"question": question, **more}) as r:
        assert r.headers["Content-Type"].startswith("application/x-ndjson")
        return [json.loads(line) for line in r]


@pytest.fixture
def app(server, data):  # noqa: F811
    base, state = server
    state.cache = data
    state.cache_fp = state._fingerprint()
    state._live = (None, time.monotonic(), {"error": "offline"})
    return base, state


def test_status_lists_what_is_loaded(app, fakes):
    base, _ = app
    fakes(lmstudio=LOADED)
    d = json.loads(urllib.request.urlopen(base + "/api/ask").read())
    assert d["servers"] == [{"id": "lmstudio", "label": "LM Studio", "needs_key": False, "models": 1}]
    assert d["models"][0]["title"] == "Qwen" and d["models"][0]["context"] == 8192


def test_an_answer_streams_with_the_facts_it_was_given(app, fakes):
    base, state = app
    [f] = fakes(lmstudio=LOADED)
    first, *rest = [e for e in _ask(base, state, "What should I do next?") if "wait" not in e]
    assert first["model"] == "Qwen" and first["used"][0] == "Your account"
    assert "".join(e.get("text", "") for e in rest) == "Run Olympus." and rest[-1] == {
        "done": True,
        "cut": False,
    }
    sent = f.asked[0][1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user"] and first["facts"] in sent[0]["content"]


def test_asking_needs_the_launch_token(app, fakes):
    base, state = app
    [f] = fakes(lmstudio=LOADED)
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base, state, {"question": "hi"}, token=False)
    assert err.value.code == 403 and not f.asked


@pytest.mark.parametrize(
    ("routes", "body", "says"),
    [
        ({}, {"question": "hi"}, "No local model server"),
        ({"/api/v1/models": {"models": [_lm("on-disk")]}}, {"question": "hi"}, "no chat model is loaded"),
        ({"/api/v1/models": (401, {})}, {"question": "hi"}, "API key"),
        (LOADED, {"question": "  "}, "Type a question"),
        (LOADED, {"question": "x" * 2001}, "too long"),
        ({"/api/v1/models": {"models": [_lm("tiny", ("tiny", 1024))]}}, {"question": "hi"}, "context length"),
    ],
)
def test_what_stops_a_question_is_said_before_the_answer(app, fakes, routes, body, says):
    base, state = app
    [f] = fakes(lmstudio=routes)
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base, state, body)
    assert err.value.code == 400 and says in json.loads(err.value.read())["error"]
    assert not f.asked  # and never a chat request, which could make LM Studio load a model


def test_the_chosen_model_answers_while_it_is_loaded(app, fakes):
    base, state = app
    [f] = fakes(
        lmstudio={**LOADED, "/api/v1/models": {"models": [_lm("a", ("a", 8192)), _lm("b", ("b", 8192))]}}
    )
    _ask(base, state, "hi", model=f"lmstudio|{f.port}|b")
    _ask(base, state, "hi", model=f"lmstudio|{f.port}|gone")
    assert [b["model"] for _, b in f.asked] == ["b", "a"]


def test_a_follow_up_is_about_the_item_before(app, fakes, monkeypatch: pytest.MonkeyPatch):
    base, state = app
    [f] = fakes(lmstudio=LOADED)
    monkeypatch.setattr(state, "how_to_get", lambda uid: {"name": "Rhino Prime", "sources": [], "parts": []})
    history = [
        {"role": "user", "content": "tell me about Rhino Prime"},
        {"role": "assistant", "content": "It is."},
    ]
    first = _ask(base, state, "and how do I get it?", history=[*history, {"role": "system", "content": "x"}])[
        0
    ]
    assert first["used"][1] == "Rhino Prime"
    assert [m["role"] for m in f.asked[0][1]["messages"]] == ["system", "user", "assistant", "user"]


def test_a_long_conversation_leaves_room_for_the_facts(app, fakes):
    base, state = app
    [f] = fakes(lmstudio=LOADED)
    history = [{"role": r, "content": "word " * 600} for _ in range(6) for r in ("user", "assistant")]
    _ask(base, state, "next?", history=history)
    body = f.asked[0][1]
    used = sum(estimate_tokens(m["content"]) for m in body["messages"])
    assert used + body["max_tokens"] <= 8192
    assert body["messages"][1]["role"] == "user"


def test_only_reasoning_and_no_answer_is_an_error(app, fakes):
    base, state = app
    fakes(lmstudio={**LOADED, CHAT: _sse({"reasoning_content": "hm"}, reason="length")})
    assert "used all its room for reasoning" in _ask(base, state, "hi")[-1]["error"]


def test_closing_the_page_stops_the_model(app, fakes):
    base, state = app
    [f] = fakes(lmstudio={**LOADED, CHAT: _sse(*["word "] * 200)})
    f.gap = 0.02
    r = _post(base, state, {"question": "hi"})
    assert json.loads(r.readline())["model"] == "Qwen"
    r.close()
    assert f.closed_early.wait(10)


def test_waiting_for_the_first_word_keeps_the_line_open(app, fakes):
    base, state = app
    [f] = fakes(lmstudio={**LOADED, CHAT: _sse("Done.")})
    f.gap = 0.6  # the first word comes after more than a second
    events = _ask(base, state, "hi")
    assert {"wait": True} in events and events[-1]["done"]


def test_room_is_split_between_facts_and_answer():
    for context in (None, 4096, 8192, 32768, 262144):
        answer, sent = app_ask.room_for(context)
        assert 700 <= answer <= 8192 and answer + sent == (context or app_ask.DEFAULT_CONTEXT)


# -- the page ----------------------------------------------------------------------------------


def test_the_page_links_to_where_each_program_is_found():
    page = page_source()
    assert '{id:"ask", label:"Ask", ab:"Ask"}' in page
    for url in ("https://lmstudio.ai/download", "https://ollama.com/download", "https://ollama.com/library"):
        assert url in page


def test_a_models_markdown_is_escaped(tmp_path: Path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    page = page_source()
    esc = re.search(r"^var esc=.*$", page, re.MULTILINE).group(0)
    funcs = page[page.index("function askInline(") : page.index("function askAnswerHtml(")]
    text = "# Do **this**\n1. Run `Olympus`\n2. <img src=x onerror=alert(1)>\n\n- [a](javascript:alert(1))\n* **b**\n\ndone *now*, 2 * 3 * 4\n---\n-"
    js = tmp_path / "md.js"
    js.write_text(f"{esc}\n{funcs}\nconsole.log(askMd({json.dumps(text)}));", encoding="utf-8")
    r = subprocess.run([node, str(js)], capture_output=True, text=True, check=True, encoding="utf-8")  # noqa: S603
    assert r.stdout.strip() == (
        '<p><b>Do this</b></p><ol start="1"><li>Run <code>Olympus</code></li>'
        "<li>&lt;img src=x onerror=alert(1)&gt;</li></ol><ul><li>[a](javascript:alert(1))</li><li><b>b</b></li></ul>"
        "<p>done <i>now</i>, 2 * 3 * 4</p>"
    )
