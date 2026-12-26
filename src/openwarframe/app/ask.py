"""The Ask view's routes, kept apart from server.py.

GET  /api/ask         the model servers running here and the chat models they have loaded
GET  /api/ask/cloud   the cloud providers, which of them have a key, and the models it opens
POST /api/ask/key     {provider, key} checks and saves a key; {provider, remove: true} removes it
POST /api/ask         {question, history, model} -> the answer as it is written, one JSON object a line:

    {"model", "server", "cloud", "facts", "used", "left_out"}   first: who answers, what it was told
    {"thinking": true} | {"text": "..."} | {"reset": true} | {"wait": true} | {"note": "..."}
    {"done": true, "cut": false, "tokens": [in, out]}   or   {"error": "...", "link": [url, text]}   last

Account facts leave the computer only when the question names a cloud model by its id. No other
case ends up at one: with no local model loaded, the question fails. A saved key is never sent back
to the page.
"""

from __future__ import annotations

import json
import logging
import queue
import sqlite3
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

from ..ask import ChatError, LocalModel, NameIndex, build_facts, cloud, find_servers, keys, stream_chat
from ..ask.cloud import CloudModel, Provider
from ..ask.facts import INSTRUCTIONS, estimate_tokens

log = logging.getLogger(__name__)

DEFAULT_CONTEXT = 4096  # when the server does not say how much the model holds
CLOUD_CONTEXT = 32_000  # cloud models hold far more, but the player pays for every token sent
MAX_FACTS = 6000  # tokens; more only makes a small model slower and less exact
MIN_FACTS = 400
MAX_QUESTION = 2000  # characters
MAX_HISTORY = 8  # messages
LIVE_OK_FOR = 300  # seconds: use the world state the page already loaded instead of waiting for a new one
LIST_OK_FOR = 3600  # seconds before a provider is asked again which models it has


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
            q.put({"error": str(exc), "link": exc.link} if exc.link else {"error": str(exc)})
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


class Cloud:
    """The player's API keys and the models each one opens, remembered while the app runs."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.keys: dict[str, str] | None = None  # read once: macOS may ask the player each time
        self.lists: dict[str, tuple[float, list[CloudModel]]] = {}

    def _keys(self) -> dict[str, str]:
        with self.lock:
            if self.keys is None:
                found = {p.id: keys.load(p.label) for p in cloud.PROVIDERS}
                self.keys = {pid: key for pid, key in found.items() if key}
            return dict(self.keys)

    def _models(self, p: Provider, key: str) -> list[CloudModel]:
        kept = self.lists.get(p.id)
        if kept and time.monotonic() - kept[0] < LIST_OK_FOR:
            return kept[1]
        found = cloud.find_models(p, key)
        self.lists[p.id] = (time.monotonic(), found)
        return found

    def _row(self, p: Provider, key: str | None) -> dict:
        row: dict = {
            "id": p.id,
            "label": p.label,
            "makes": p.makes,
            "note": p.note,
            "links": {
                "keys": p.keys_url,
                "prices": p.prices_url,
                "usage": p.usage_url,
                "billing": p.billing_url,
                "data": p.data_url,
            },
            "has_key": bool(key),
            "models": [],
        }
        if key:
            try:
                row["models"] = [
                    {"id": m.id, "title": m.title, "server": m.label, "price": m.price}
                    for m in self._models(p, key)
                ]
            except ChatError as exc:
                row["error"] = str(exc)
        return row

    def status(self) -> dict:
        """Asks only the providers the player saved a key for, and only for their list of models."""
        out: dict = {"place": keys.place()}
        try:
            have = self._keys()
        except keys.KeyStoreError as exc:
            have = {}
            out["error"] = str(exc)
        with ThreadPoolExecutor(max_workers=len(cloud.PROVIDERS)) as pool:
            out["providers"] = list(pool.map(lambda p: self._row(p, have.get(p.id)), cloud.PROVIDERS))
        return out

    def change_key(self, body: bytes) -> dict:
        req = json.loads(body.decode("utf-8") or "{}")
        p = cloud.provider(str(req.get("provider") or "")) if isinstance(req, dict) else None
        if p is None:
            raise ValueError("Choose a service first.")
        try:
            if req.get("remove") is True:
                keys.remove(p.label)
                self._forget(p)
                log.info("API key for %s removed", p.label)
                return self.status()
            key = self._checked(p, str(req.get("key") or "").strip())
            found = cloud.find_models(p, key)  # refuses a wrong key before anything is saved
            try:
                keys.save(p.label, key)
            finally:  # a failed save has already removed the key before it
                self._forget(p)
        except (ChatError, keys.KeyStoreError) as exc:
            raise ValueError(str(exc)) from exc
        self.lists[p.id] = (time.monotonic(), found)
        log.info("API key for %s saved", p.label)
        first = next((m.id for m in found if m.name == p.first), None)
        return {**self.status(), "first": first}

    def _forget(self, p: Provider) -> None:
        with self.lock:
            self.keys = None
        self.lists.pop(p.id, None)

    @staticmethod
    def _checked(p: Provider, key: str) -> str:
        if not key:
            raise ValueError("Paste your API key first.")
        if not 10 <= len(key) <= keys.MAX_LENGTH or not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("That does not look like an API key. Copy the whole key and nothing else.")
        owner = cloud.whose_key(key)
        if owner and owner != p:  # say so before the key goes to the wrong company
            raise ValueError(f"That looks like a key for {owner.label}. Choose {owner.label} as the service.")
        return key

    def model(self, wanted: str) -> tuple[CloudModel, str]:
        """The cloud model with this id and the key for it."""
        try:
            for p in cloud.PROVIDERS:
                key = self._keys().get(p.id) if wanted.startswith(f"cloud|{p.id}|") else None
                if key:
                    for m in self._models(p, key):
                        if m.id == wanted:
                            return m, key
        except (ChatError, keys.KeyStoreError) as exc:
            raise ValueError(str(exc)) from exc
        raise ValueError("That cloud model is not available any more. Pick another model.")


class Ask:
    def __init__(self, state) -> None:
        self.state = state
        self.cloud = Cloud()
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

    def _pick(self, wanted: str) -> tuple[LocalModel | CloudModel, str]:
        """The model to ask, and the API key if it is a cloud one: the chosen model, or the first
        local one when the chosen local model is not loaded any more."""
        if wanted.startswith("cloud|"):
            return self.cloud.model(wanted)
        servers = find_servers()
        models = [m for s in servers for m in s.models]
        if models:
            return next((m for m in models if m.id == wanted), models[0]), ""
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
        model, key = self._pick(str(req.get("model") or ""))
        messages, max_tokens, first = self._messages(model, data, question, history)
        stop = threading.Event()
        with self.lock:  # one answer at a time: a new question ends the one before it
            if self.stop:
                self.stop.set()
            self.stop = stop
        if isinstance(model, CloudModel):
            said = cloud.stream_chat(model, key, messages, max_tokens=max_tokens, stop=stop)
        else:
            said = stream_chat(model, messages, max_tokens=max_tokens, stop=stop)
        return _with_heartbeat(self._events(model, said, first), stop)

    def _messages(
        self, model: LocalModel | CloudModel, data: dict, question: str, history: list[dict]
    ) -> tuple[list[dict], int, dict]:
        in_cloud = isinstance(model, CloudModel)
        context = min(model.context or CLOUD_CONTEXT, CLOUD_CONTEXT) if in_cloud else model.context
        max_tokens, room = room_for(context)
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
            if in_cloud:
                raise ValueError(f"{model.title} holds too little text for this. Pick another model.")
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
            "cloud": in_cloud,
            "facts": facts.text,
            "used": facts.used,
            "left_out": facts.left_out,
        }
        return messages, max_tokens, first

    @staticmethod
    def _events(
        model: LocalModel | CloudModel, stream: Iterator[tuple[str, object]], first: dict
    ) -> Iterator[dict]:
        yield first
        said = thinking = False
        tokens: dict = {}
        for kind, text in stream:
            if kind == "usage":
                tokens = {"tokens": text}
            elif kind == "by":
                yield {
                    "note": f"{model.title} declined this question, so Anthropic had {text} answer it."
                    if model.label == "Anthropic"
                    else f"{model.label} had {text} answer this."
                }
            elif kind == "text":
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
                    if isinstance(model, CloudModel):
                        raise ChatError(
                            f"{model.title} sent an empty answer. Ask again, or pick another model."
                        )
                    raise ChatError(
                        f"{model.title} used all its room for reasoning and never answered. Load it with a "
                        "larger context length, or turn reasoning off for it."
                        if text == "length"
                        else f"{model.title} sent an empty answer. Ask again, or try another model."
                    )
                yield {"done": True, "cut": text == "length", **tokens}


def ask_for(state) -> Ask:
    a = getattr(state, "_ask", None)
    if a is None:
        a = state._ask = Ask(state)
    return a
