"""Model servers on this computer: which one has a model loaded, and a streamed chat with it.

Three servers are known by their usual ports: LM Studio (1234), Ollama (11434) and llama.cpp's
llama-server (9931, and 8080 in older versions). Only 127.0.0.1 is ever asked, and only a model
that is already loaded is used: naming any other one would make LM Studio or Ollama load it,
which can take many gigabytes of memory while a game is running.

Something else may be listening on these ports, so an answer only counts when it has the
server's own shape, and nothing about the account is sent before that.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

import httpx

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
CONNECT_TIMEOUT = 0.5  # Windows takes 2 s to refuse a closed local port; an open one answers at once
PROBE_TIMEOUT = 4.0
FIRST_WORD_TIMEOUT = 600.0  # a long prompt on a slow processor can take minutes before the first word
TEMPERATURE = 0.3


class ChatError(Exception):
    """The model could not answer. The message is written for the player; ``link`` is the
    (address, text) of the page where they can fix it."""

    def __init__(self, message: str, link: tuple[str, str] | None = None) -> None:
        super().__init__(message)
        self.link = link


@dataclass(frozen=True)
class LocalModel:
    server: str  # "lmstudio", "ollama" or "llamacpp"
    label: str  # "LM Studio"
    base: str  # "http://127.0.0.1:1234"
    name: str  # what the server calls the loaded model
    title: str  # what the player sees
    context: int | None = None  # tokens the loaded model can hold, when the server says
    reasoning_off: bool = False  # it reasons before it answers, and the server can turn that off

    @property
    def id(self) -> str:
        return f"{self.server}|{self.base.rsplit(':', 1)[-1]}|{self.name}"


@dataclass(frozen=True)
class Server:
    id: str
    label: str
    base: str
    models: list[LocalModel] = field(default_factory=list)
    needs_key: bool = False  # it answers, but only to requests that carry an API key


def _client(timeout: float) -> httpx.Client:
    # trust_env=False: a system proxy must never see requests meant for this computer
    return httpx.Client(
        timeout=httpx.Timeout(timeout, connect=CONNECT_TIMEOUT), trust_env=False, follow_redirects=False
    )


def _json(resp: httpx.Response) -> dict:
    try:
        d = resp.json()
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _rows(d: dict, key: str) -> list[dict]:
    v = d.get(key)
    return [r for r in v if isinstance(r, dict)] if isinstance(v, list) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _tokens(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def _short(name: str) -> str:
    """A model file's path or repository name, down to the part that names the model."""
    return re.sub(r"\.gguf$", "", re.split(r"[\\/]", name)[-1], flags=re.IGNORECASE) or name


def _lmstudio(client: httpx.Client, server: Server) -> Server | None:
    r = client.get(f"{server.base}/api/v1/models")
    if r.status_code in (401, 403):
        return replace(server, needs_key=True)
    d = _json(r)
    if r.status_code == 200 and isinstance(d.get("models"), list):
        found = []
        for m in _rows(d, "models"):
            if m.get("type") != "llm":  # embedding and decision models can't chat
                continue
            title = str(m.get("display_name") or m.get("key") or "")
            modes = _dict(_dict(m.get("capabilities")).get("reasoning")).get("allowed_options")
            off = isinstance(modes, list) and "off" in modes
            for inst in _rows(m, "loaded_instances"):
                if inst.get("id"):
                    ctx = _tokens(_dict(inst.get("config")).get("context_length"))
                    name = str(inst["id"])
                    found.append(
                        LocalModel(server.id, server.label, server.base, name, title or name, ctx, off)
                    )
        return replace(server, models=found)
    # LM Studio before 0.4 only has the older list
    r = client.get(f"{server.base}/api/v0/models")
    d = _json(r)
    if r.status_code != 200 or not any("state" in m for m in _rows(d, "data")):
        return None  # another program on this port
    return replace(
        server,
        models=[
            LocalModel(
                server.id,
                server.label,
                server.base,
                str(m["id"]),
                _short(str(m["id"])),
                _tokens(m.get("loaded_context_length")),
            )
            for m in _rows(d, "data")
            if m.get("state") == "loaded" and m.get("type") in ("llm", "vlm") and m.get("id")
        ],
    )


def _ollama(client: httpx.Client, server: Server) -> Server | None:
    r = client.get(f"{server.base}/api/ps")
    d = _json(r)
    if r.status_code != 200 or "models" not in d:
        return None
    found = []
    for m in _rows(d, "models"):
        name = str(m.get("model") or m.get("name") or "")
        if not name:
            continue
        about = _json(client.post(f"{server.base}/api/show", json={"model": name}))
        if any(x.get(k) for x in (m, about) for k in ("remote_host", "remote_model")):
            continue  # a cloud model: Ollama would pass the player's data on to its servers
        can = about.get("capabilities")
        if isinstance(can, list) and "completion" not in can:
            continue  # an embedding model, loaded by some other program
        ctx = _tokens(m.get("context_length"))
        off = isinstance(can, list) and "thinking" in can
        found.append(LocalModel(server.id, server.label, server.base, name, name, ctx, off))
    return replace(server, models=found)


def _llamacpp(client: httpx.Client, server: Server) -> Server | None:
    r = client.get(f"{server.base}/v1/models")
    if r.status_code != 200:
        return None
    rows = [m for m in _rows(_json(r), "data") if m.get("owned_by") == "llamacpp" and m.get("id")]
    if not rows:
        return None  # 8080 is a popular port: this is some other program
    found = []
    for m in rows:
        # a server that switches between models lists them all, with a status
        if _dict(m.get("status")).get("value", "loaded") != "loaded":
            continue
        makes = _dict(m.get("architecture")).get("output_modalities")
        if isinstance(makes, list) and "text" not in makes:
            continue
        name = str(m["id"])
        props = client.get(f"{server.base}/props", params={"model": name})
        if props.status_code in (401, 403):
            return replace(server, needs_key=True)
        ctx = _tokens(_dict(_json(props).get("default_generation_settings")).get("n_ctx"))
        found.append(LocalModel(server.id, server.label, server.base, name, _short(name), ctx))
    return replace(server, models=found)


Probe = Callable[[httpx.Client, Server], Server | None]
SERVERS: tuple[tuple[str, str, int, Probe], ...] = (
    ("lmstudio", "LM Studio", 1234, _lmstudio),
    ("ollama", "Ollama", 11434, _ollama),
    ("llamacpp", "llama.cpp", 9931, _llamacpp),
    ("llamacpp", "llama.cpp", 8080, _llamacpp),
)


def _probe(entry: tuple[str, str, int, Probe]) -> Server | None:
    sid, label, port, probe = entry
    try:
        with _client(PROBE_TIMEOUT) as client:
            return probe(client, Server(sid, label, f"http://{HOST}:{port}"))
    except httpx.HTTPError as exc:
        log.debug("no %s on port %d: %s", label, port, exc)
        return None


def find_servers() -> list[Server]:
    """The model servers running on this computer, each with the chat models it has loaded."""
    with ThreadPoolExecutor(max_workers=len(SERVERS)) as pool:
        return [s for s in pool.map(_probe, SERVERS) if s]


# -- chat ----------------------------------------------------------------------------------------


class ThinkFilter:
    """Takes a model's written-out reasoning out of its answer.

    Servers usually send reasoning apart from the answer, but some models (or settings) leave it
    in the text between <think> tags. A few templates put the opening tag in the prompt, so only
    the closing one arrives; what came before it was reasoning, and "reset" says to drop it.
    """

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.buf = ""
        self.thinking = False

    def feed(self, text: str) -> list[tuple[str, str]]:
        self.buf += text
        out: list[tuple[str, str]] = []
        while True:
            start, end = self.buf.find(self.OPEN), self.buf.find(self.CLOSE)
            if self.thinking:
                if end < 0:
                    self.buf = self.buf[-len(self.CLOSE) :]
                    out.append(("thinking", ""))
                    return out
                self.buf, self.thinking = self.buf[end + len(self.CLOSE) :].lstrip(), False
            elif start >= 0 and (end < 0 or start < end):
                if self.buf[:start].strip():
                    out.append(("text", self.buf[:start]))
                self.buf, self.thinking = self.buf[start + len(self.OPEN) :], True
            elif end >= 0:
                out.append(("reset", ""))
                self.buf = self.buf[end + len(self.CLOSE) :].lstrip()
            else:
                # hold back an ending that could be the first half of a tag
                keep = max(
                    (n for n in range(1, len(self.CLOSE)) if self._tag_start(self.buf[-n:])), default=0
                )
                say, self.buf = self.buf[: len(self.buf) - keep], self.buf[len(self.buf) - keep :]
                if say:
                    out.append(("text", say))
                return out

    def _tag_start(self, s: str) -> bool:
        return bool(s) and (self.OPEN.startswith(s) or self.CLOSE.startswith(s))

    def flush(self) -> list[tuple[str, str]]:
        rest, self.buf = self.buf, ""
        return [("text", rest)] if rest and not self.thinking else []


def _error_text(d: dict) -> str:
    e = d.get("error")
    return str(_dict(e).get("message") or "") if isinstance(e, dict) else str(e or "")


def _refused(model: LocalModel, code: int, why: str) -> ChatError:
    log.warning("%s refused the question (%s): %s", model.label, code, why)
    if code in (401, 403):
        return ChatError(f"{model.label} asks for an API key, which OpenWarframe can't send yet.")
    if re.search(r"context|too long|too many tokens|n_ctx", why, re.IGNORECASE):
        return ChatError(
            f"The question and your account facts did not fit in the model's context. Load {model.title} "
            f"in {model.label} again with a larger context length."
        )
    return ChatError(
        f"{model.label} could not answer. Check that {model.title} is still loaded, then ask again."
    )


def _openai_event(line: str) -> dict | None:
    if not line.startswith("data:"):
        return None
    body = line[5:].strip()
    if body == "[DONE]":
        return {"done": True}
    return _dict(json.loads(body))


def _request(model: LocalModel, messages: list[dict], max_tokens: int) -> tuple[str, dict]:
    # The app has already worked the facts out. Reasoning about them first made Gemma 4 12B take
    # 61 s instead of 8 for the same answer, so it is turned off wherever the server allows it.
    if model.server == "ollama":
        # Ollama's own endpoint, because its OpenAI one can't be told the context size: it would
        # reload the model with the default (often 4,096) and silently cut the facts off
        options: dict = {"num_predict": max_tokens, "temperature": TEMPERATURE}
        if model.context:
            options["num_ctx"] = model.context
        body = {"model": model.name, "messages": messages, "stream": True, "options": options}
        if model.reasoning_off:
            body["think"] = False
        return "/api/chat", body
    body = {
        "model": model.name,
        "messages": messages,
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": TEMPERATURE,
    }
    if model.reasoning_off:
        body["reasoning_effort"] = "none"  # not in LM Studio's docs for this endpoint; tried on 0.4
    return "/v1/chat/completions", body


def _read(model: LocalModel, line: str) -> list[tuple[str, str]]:
    """One line of the server's stream as (kind, text): thinking, text or end (with the reason)."""
    if not line.strip():
        return []
    try:
        d = _dict(json.loads(line)) if model.server == "ollama" else _openai_event(line)
    except ValueError:
        return []
    if d is None:
        return []
    if d.get("error"):
        raise _refused(model, 200, _error_text(d))
    out: list[tuple[str, str]] = []
    if model.server == "ollama":
        msg, reason = _dict(d.get("message")), d.get("done_reason") or "stop"
        done = d.get("done") is True
    else:
        choice = next(iter(_rows(d, "choices")), {})
        msg, reason = _dict(choice.get("delta")), choice.get("finish_reason")
        done = bool(reason) or d.get("done") is True
        reason = reason or "stop"
    if msg.get("thinking") or msg.get("reasoning_content") or msg.get("reasoning"):
        out.append(("thinking", ""))
    if isinstance(msg.get("content"), str) and msg["content"]:
        out.append(("text", msg["content"]))
    if done:
        out.append(("end", str(reason)))
    return out


def stream_chat(
    model: LocalModel, messages: list[dict], *, max_tokens: int, stop: threading.Event | None = None
) -> Iterator[tuple[str, str]]:
    """The model's answer as it is written: ("thinking", ""), ("text", part), ("reset", "") when
    what was shown so far turned out to be reasoning, and one ("end", reason).

    Leaving the loop (or setting ``stop``) closes the connection, which makes the server stop.
    """
    path, body = _request(model, messages, max_tokens)
    think = ThinkFilter()
    try:
        with (
            _client(FIRST_WORD_TIMEOUT) as client,
            client.stream("POST", model.base + path, json=body) as resp,
        ):
            if resp.status_code != 200:
                resp.read()
                raise _refused(model, resp.status_code, _error_text(_json(resp)) or resp.text[:300])
            for line in resp.iter_lines():
                if stop is not None and stop.is_set():
                    return
                for kind, text in _read(model, line):
                    if kind == "text":
                        yield from think.feed(text)
                    elif kind == "end":
                        yield from think.flush()
                        yield "end", text
                        return
                    else:
                        yield kind, text
    except httpx.TimeoutException as exc:
        raise ChatError(f"{model.label} took too long to answer. A smaller model answers sooner.") from exc
    except httpx.HTTPError as exc:
        log.warning("%s stopped answering: %s", model.label, exc)
        raise ChatError(f"{model.label} stopped answering. Check that it is still running.") from exc
    raise ChatError(f"{model.label} stopped in the middle of the answer. Ask again.")
