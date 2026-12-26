"""The Ask view's routes, kept apart from server.py.

GET  /api/ask   the model servers running here and the chat models they have loaded
POST /api/ask   {question, history, model} -> the answer as it is written, one JSON object a line:

    {"model", "server", "facts", "used", "left_out"}   first: who answers, and what it was told
    {"thinking": true} | {"text": "..."} | {"reset": true} | {"wait": true}
    {"done": true, "cut": false}   or   {"error": "..."}   last

Nothing here leaves the computer: ask.local only talks to 127.0.0.1.
"""

from __future__ import annotations

import json
import logging
import queue
import sqlite3
import threading
import time
from collections.abc import Iterator

from ..ask import ChatError, LocalModel, NameIndex, build_facts, find_servers, stream_chat
from ..ask.facts import INSTRUCTIONS, estimate_tokens

log = logging.getLogger(__name__)

DEFAULT_CONTEXT = 4096  # when the server does not say how much the model holds
MAX_FACTS = 6000  # tokens; more only makes a small model slower and less exact
MIN_FACTS = 400
MAX_QUESTION = 2000  # characters
MAX_HISTORY = 8  # messages
LIVE_OK_FOR = 300  # seconds: use the world state the page already loaded instead of waiting for a new one


def room_for(context: int | None) -> tuple[int, int]:
    """(tokens kept free for the answer, tokens for everything that is sent)."""
    context = context or DEFAULT_CONTEXT
    answer = min(8192, max(700, int(context * 0.35)))  # models that reason first need a lot of it
    return answer, context - answer


def _with_heartbeat(events: Iterator[dict], stop: threading.Event) -> Iterator[dict]:
    """``events``, with a {"wait": true} for every second without one.

    A model can read a long prompt for a minute before its first word. Writing something every
    second is how the server notices that the page is gone or Stop was pressed.
    """
    q: queue.Queue[dict | None] = queue.Queue()

    def run() -> None:
        try:
            for e in events:
                q.put(e)
        except ChatError as exc:
            q.put({"error": str(exc)})
        except Exception:  # noqa: BLE001 - shown on the page, details in the log
            log.exception("the answer failed")
            q.put({"error": "The answer failed. The details are in the log file."})
        finally:
            q.put(None)

    threading.Thread(target=run, name="ask", daemon=True).start()
    try:
        while True:
            try:
                e = q.get(timeout=1.0)
            except queue.Empty:
                yield {"wait": True}
                continue
            if e is None:
                return
            yield e
    finally:
        stop.set()


class Ask:
    def __init__(self, state) -> None:
        self.state = state
        self.lock = threading.Lock()
        self.stop: threading.Event | None = None  # of the answer being written
        self._names: tuple[int, NameIndex] | None = None

    def status(self) -> dict:
        servers = find_servers()
        return {
            "servers": [
                {"id": s.id, "label": s.label, "needs_key": s.needs_key, "models": len(s.models)}
                for s in servers
            ],
            "models": [
                {"id": m.id, "title": m.title, "server": m.label, "context": m.context}
                for s in servers
                for m in s.models
            ],
        }

    def _pick(self, wanted: str | None) -> LocalModel:
        """The model to ask: the chosen one if it is still loaded, else the first that is."""
        servers = find_servers()
        models = [m for s in servers for m in s.models]
        if models:
            return next((m for m in models if m.id == wanted), models[0])
        if any(s.needs_key for s in servers):
            label = next(s.label for s in servers if s.needs_key)
            raise ValueError(f"{label} asks for an API key, which OpenWarframe can't send yet.")
        if servers:
            raise ValueError(f"{servers[0].label} is running, but no chat model is loaded in it.")
        raise ValueError("No local model server is running on this computer.")

    def _index(self, data: dict) -> NameIndex:
        if self._names is None or self._names[0] != id(data):
            path = self.state.settings.codex_path
            rows: list = []
            if path.exists():
                conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
                try:
                    rows = conn.execute("SELECT unique_name, name, category FROM item").fetchall()
                finally:
                    conn.close()
            self._names = (id(data), NameIndex(rows, data.get("items") or [], data.get("relics") or []))
        return self._names[1]

    def _live(self) -> dict | None:
        cached = self.state._live
        if cached and time.monotonic() - cached[1] < LIVE_OK_FOR:
            return cached[2]
        try:
            return self.state.live()
        except Exception as exc:  # noqa: BLE001 - offline: the account facts still work
            log.info("no world state for the question: %s", exc)
            return None

    def answer(self, body: bytes) -> Iterator[dict]:
        """Checks the request and finds the model now; the answer itself comes from the iterator."""
        req = json.loads(body.decode("utf-8") or "{}")
        question = str(req.get("question") or "").strip() if isinstance(req, dict) else ""
        if not question:
            raise ValueError("Type a question first.")
        if len(question) > MAX_QUESTION:
            raise ValueError(f"That question is too long. Keep it under {MAX_QUESTION:,} characters.")
        history = [
            {"role": h["role"], "content": h["content"]}
            for h in (req.get("history") if isinstance(req.get("history"), list) else [])
            if isinstance(h, dict)
            and h.get("role") in ("user", "assistant")
            and isinstance(h.get("content"), str)
            and h["content"].strip()
        ][-MAX_HISTORY:]
        data = self.state.build()
        if data.get("error"):
            raise ValueError(data["error"])
        model = self._pick(str(req.get("model") or ""))
        messages, max_tokens, first = self._messages(model, data, question, history)
        stop = threading.Event()
        with self.lock:  # one answer at a time: a new question ends the one before it
            if self.stop:
                self.stop.set()
            self.stop = stop
        return _with_heartbeat(self._events(model, messages, max_tokens, first, stop), stop)

    def _messages(
        self, model: LocalModel, data: dict, question: str, history: list[dict]
    ) -> tuple[list[dict], int, dict]:
        max_tokens, room = room_for(model.context)
        room -= estimate_tokens(INSTRUCTIONS) + estimate_tokens(question) + 60  # 60: the chat template
        kept: list[dict] = []
        talk = room // 4  # earlier messages, newest first, in at most a quarter of the room
        for h in reversed(history):
            talk -= estimate_tokens(h["content"])
            if talk < 0:
                break
            kept.insert(0, h)
        while kept and kept[0]["role"] != "user":  # some chat templates insist on this order
            kept.pop(0)
        room -= sum(estimate_tokens(h["content"]) for h in kept)
        if room < MIN_FACTS:
            raise ValueError(
                f"{model.title} was loaded with room for only {model.context or DEFAULT_CONTEXT:,} tokens. "
                f"Load it again in {model.label} with a context length of 8,192 or more."
            )
        index = self._index(data)
        ids, rest = index.find(question)
        if not ids:  # "and where do I farm it?" is about the item in the question before
            before = next((h["content"] for h in reversed(kept) if h["role"] == "user"), "")
            ids = index.find(before)[0] if len(question) < 80 else []
        goals = [g for g in self.state.get_prefs().get("goals", []) if isinstance(g, str)]
        facts = build_facts(
            data,
            rest,
            budget=min(MAX_FACTS, room),
            live=self._live(),
            goals=goals,
            goal_names=self.state.names(goals),
            named=[(uid, self.state.how_to_get(uid)) for uid in ids],
        )
        system = f"{INSTRUCTIONS}\n\n# Facts\n\n{facts.text}"
        if facts.left_out:
            system += (
                "\n\nNot shown here for lack of room, but in the app: " + ", ".join(facts.left_out) + "."
            )
        messages = [
            {"role": "system", "content": system},
            *kept,
            {"role": "user", "content": question},
        ]
        first = {
            "model": model.title,
            "server": model.label,
            "facts": facts.text,
            "used": facts.used,
            "left_out": facts.left_out,
        }
        return messages, max_tokens, first

    @staticmethod
    def _events(
        model: LocalModel, messages: list[dict], max_tokens: int, first: dict, stop: threading.Event
    ) -> Iterator[dict]:
        yield first
        said = thinking = False
        for kind, text in stream_chat(model, messages, max_tokens=max_tokens, stop=stop):
            if kind == "text":
                said, thinking = True, False
                yield {"text": text}
            elif kind == "thinking" and not thinking:
                thinking = True
                yield {"thinking": True}
            elif kind == "reset":
                said = False
                yield {"reset": True}
            elif kind == "end":
                if not said:
                    raise ChatError(
                        f"{model.title} used all its room for reasoning and never answered. Load it with a "
                        "larger context length, or turn reasoning off for it."
                        if text == "length"
                        else f"{model.title} sent an empty answer. Ask again, or try another model."
                    )
                yield {"done": True, "cut": text == "length"}


def ask_for(state) -> Ask:
    a = getattr(state, "_ask", None)
    if a is None:
        a = state._ask = Ask(state)
    return a
