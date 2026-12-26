"""Cloud models, used with the player's own API key: which ones a key opens, and a streamed chat.

Google and OpenRouter use OpenAI's chat format. OpenAI itself gets its newer Responses format, because
its current models take lookups only there. Claude has its own, because Anthropic says its
OpenAI-compatible layer is for testing. A key only ever goes to its own provider, over
HTTPS and without following redirects, and what a provider says in an error is logged only after
the key is taken out of it: OpenAI's repeats the key it was sent.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

import httpx

from ..logsafe import MASK, redact
from .local import (
    Call,
    ChatError,
    ThinkFilter,
    ToolCalls,
    Turn,
    _dict,
    _openai_event,
    _rows,
    _tokens,
    functions,
    read_args,
)

log = logging.getLogger(__name__)

CONNECT_TIMEOUT = 10.0
LIST_TIMEOUT = 20.0
SILENCE_TIMEOUT = 180.0  # a model that reasons can be quiet for a minute or two
ANTHROPIC_VERSION = "2026-10-21"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass(frozen=True)
class Provider:
    id: str
    label: str  # the company that gets the question
    makes: str  # what it is known for
    base: str
    first: str  # the model to start with; "" where the player has to choose
    prefixes: tuple[str, ...]  # how its keys start
    keys_url: str
    prices_url: str
    usage_url: str
    billing_url: str
    data_url: str  # what the company says it does with what it is sent
    note: str = ""


PROVIDERS: tuple[Provider, ...] = (
    Provider(
        id="anthropic",
        label="Anthropic",
        makes="Claude",
        base="https://api.anthropic.com",
        first="claude-opus-5-6",
        prefixes=("sk-ant-",),
        keys_url="https://platform.claude.com/settings/keys",
        prices_url="https://platform.claude.com/docs/en/about-claude/pricing",
        usage_url="https://platform.claude.com/usage",
        billing_url="https://platform.claude.com/settings/billing",
        data_url="https://www.anthropic.com/legal/commercial-terms",
    ),
    Provider(
        id="openai",
        label="OpenAI",
        makes="GPT",
        base="https://api.openai.com",
        first="gpt-6.3-astra",
        prefixes=("sk-",),
        keys_url="https://platform.openai.com/api-keys",
        prices_url="https://openai.com/api/pricing/",
        usage_url="https://platform.openai.com/usage",
        billing_url="https://platform.openai.com/settings/organization/billing",
        data_url="https://developers.openai.com/api/docs/guides/your-data",
    ),
    Provider(
        id="google",
        label="Google",
        makes="Gemini",
        base="https://generativelanguage.googleapis.com",
        first="gemini-helium",
        prefixes=("AIza", "AQ."),
        keys_url="https://aistudio.google.com/apikey",
        prices_url="https://aistudio.google.com/docs/pricing",
        usage_url="https://aistudio.google.com/usage",
        billing_url="https://aistudio.google.com/usage",
        data_url="https://aistudio.google.com/docs/terms",
        note="With a free key, Google may use what you send to improve its products, and people may read it.",
    ),
    Provider(
        id="openrouter",
        label="OpenRouter",
        makes="models from many companies",
        base="https://openrouter.ai",
        first="",
        prefixes=("sk-or-",),
        keys_url="https://openrouter.ai/settings/keys",
        prices_url="https://openrouter.ai/models",
        usage_url="https://openrouter.ai/activity",
        billing_url="https://openrouter.ai/settings/credits",
        data_url="https://openrouter.ai/settings/privacy",
        note="OpenRouter passes your question on to the company that runs the model you choose.",
    ),
)


@dataclass(frozen=True)
class CloudModel:
    provider: Provider
    name: str  # what the provider calls it
    title: str  # what the player sees
    context: int | None = None
    price: str = ""  # only OpenRouter's list says
    max_output: int | None = None
    tuning: dict = field(default_factory=dict)  # optional settings: see stream_chat
    tools: bool = True  # it can request lookups

    @property
    def id(self) -> str:
        return f"cloud|{self.provider.id}|{self.name}"

    @property
    def label(self) -> str:
        return self.provider.label


def provider(pid: str) -> Provider | None:
    return next((p for p in PROVIDERS if p.id == pid), None)


def whose_key(key: str) -> Provider | None:
    """The provider a key belongs to by the way it starts, so it is not sent to another company."""
    known = [(len(start), p) for p in PROVIDERS for start in p.prefixes if key.startswith(start)]
    return max(known, key=lambda k: k[0])[1] if known else None


def _client(timeout: float) -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(timeout, connect=CONNECT_TIMEOUT), follow_redirects=False)


def _headers(p: Provider, key: str) -> dict[str, str]:
    if p.id == "anthropic":
        return {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
    return {"Authorization": f"Bearer {key}"}


# -- errors --------------------------------------------------------------------------------------


def _error_of(d) -> tuple[str, str]:
    """(kind, message) of a provider's error answer. Gemini wraps its answer in a list."""
    if isinstance(d, list):
        d = d[0] if d else {}
    e = _dict(d).get("error")
    if not isinstance(e, dict):
        return "", str(e or "")
    kinds = [e.get("type"), e.get("code"), e.get("status")]
    return " ".join(str(k) for k in kinds if k), str(e.get("message") or "")


def _error_in(resp: httpx.Response) -> tuple[str, str]:
    try:
        return _error_of(resp.json())
    except ValueError:
        return "", ""


def _bad_key(status: int, why: str) -> bool:
    return status == 401 or (status == 400 and "api key" in why.lower())  # 400: Gemini


def _refused(p: Provider, key: str, status: int, kind: str, why: str, title: str = "") -> ChatError:
    inside = re.search(r"\b[45]\d\d\b", kind)
    if status == 200 and inside:  # the error came in the middle of a stream
        status = int(inside[0])
    bad_key = _bad_key(status, why)
    said = "" if bad_key else redact(why.replace(key, MASK))[:300]
    log.warning("%s refused a request (%s %s): %s", p.label, status, kind, said)
    billing = (p.billing_url, f"Open your {p.label} billing page")
    if bad_key:
        return ChatError(
            f"{p.label} did not accept your API key. Copy it again or make a new one, and save it under Cloud models.",
            (p.keys_url, f"Open your {p.label} API keys"),
        )
    if status == 402 or re.search(r"insufficient_quota|billing_error", kind) or "credit balance" in why:
        return ChatError(f"Your {p.label} account has no credit left for this.", billing)
    if status == 403:
        return ChatError(
            f"{p.label} does not let this API key do that. Use a key without restrictions.",
            (p.keys_url, f"Open your {p.label} API keys"),
        )
    if status == 429 or "rate_limit" in kind:
        return ChatError(
            f"You reached a limit of your {p.label} account. Wait a minute and ask again, or pick another model.",
            (p.usage_url, f"Open your {p.label} usage"),
        )
    if status == 404 and title:
        return ChatError(f"{p.label} does not offer {title} to your account. Pick another model.")
    if status == 413 or re.search(r"context|too long|too many tokens", why, re.IGNORECASE):
        return ChatError("That was too much text for the model. Start a new conversation and ask again.")
    if status >= 500 or "overloaded" in kind:
        return ChatError(f"{p.label} is overloaded or has a problem. Ask again in a minute.")
    code = f" ({status})" if status != 200 else ""
    return ChatError(f"{p.label} could not answer{code}. The details are in the log file.")


def _unreachable(p: Provider, exc: httpx.HTTPError) -> ChatError:
    log.warning("no answer from %s: %s", p.label, type(exc).__name__)
    if isinstance(exc, httpx.ReadTimeout):
        return ChatError(f"{p.label} took too long to answer. Ask again.")
    return ChatError(f"Could not reach {p.label}. Check your internet connection and try again.")


# -- which models a key opens --------------------------------------------------------------------


def _get(client: httpx.Client, p: Provider, key: str, path: str, headers: dict | None = None) -> dict:
    resp = client.get(p.base + path, headers=headers or _headers(p, key))
    if resp.status_code != 200:
        raise _refused(p, key, resp.status_code, *_error_in(resp))
    try:
        return _dict(resp.json())
    except ValueError:
        raise ChatError(f"{p.label} sent an answer OpenWarframe can't read. Try again later.") from None


def _anthropic(client: httpx.Client, p: Provider, key: str) -> list[CloudModel]:
    found = []
    for m in _rows(_get(client, p, key, "/v1/models?limit=1000"), "data"):
        name = str(m.get("id") or "")
        if not name:
            continue
        # Claude 5 and later always reason before they answer. The facts are already worked out, so
        # the lowest effort is enough. Older models refuse the setting.
        effort = _dict(_dict(m.get("capabilities")).get("effort"))
        tuning: dict = {}
        if _dict(effort.get("low")).get("supported"):
            tuning["output_config"] = {"effort": "low"}
        if re.match(r"claude-(fable-5|opus-5|sonnet-5-[56])", name):
            tuning["fallbacks"] = "default"
        found.append(
            CloudModel(
                p,
                name,
                str(m.get("display_name") or name),
                _tokens(m.get("max_input_tokens")),
                max_output=_tokens(m.get("max_tokens")),
                tuning=tuning,
            )
        )
    return found


# The list has everything OpenAI makes and does not say what can chat. GPT-3.5 and GPT-4 are left
# out because the older ones hold too little text; Pro and Codex models need another endpoint.
_GPT = re.compile(r"(gpt-(4o|4\.\d|[5-9]|\d\d)|o\d|chatgpt-)")
_NOT_CHAT = re.compile(
    r"audio|realtime|live|image|tts|transcri|translat|search|instruct|embed|moderat|codex|research|-pro\b"
)
_DATED = re.compile(r"-\d{4}-\d{2}-\d{2}$")


def _openai(client: httpx.Client, p: Provider, key: str) -> list[CloudModel]:
    rows = _rows(_get(client, p, key, "/v1/models"), "data")
    names = {str(m.get("id")) for m in rows}
    rows = [
        m
        for m in rows
        if _GPT.match(str(m.get("id")))
        and not _NOT_CHAT.search(str(m["id"]))
        and not (_DATED.search(m["id"]) and _DATED.sub("", m["id"]) in names)
    ]
    rows.sort(key=lambda m: _tokens(m.get("created")) or 0, reverse=True)
    return [CloudModel(p, m["id"], m["id"], tuning={"reasoning": {"effort": "low"}}) for m in rows]


def _google(client: httpx.Client, p: Provider, key: str) -> list[CloudModel]:
    # Gemini's own list, because the OpenAI-style one does not say what each model can do
    d = _get(client, p, key, "/v1beta/models?pageSize=1000", {"x-goog-api-key": key})
    found = []
    for m in _rows(d, "models"):
        name = str(m.get("name") or "").removeprefix("models/")
        can = m.get("supportedGenerationMethods")
        if not name.startswith("gemini-") or not isinstance(can, list) or "generateContent" not in can:
            continue
        if re.search(r"image|tts|audio|live|embed|robotics|computer-use", name):
            continue
        tuning = {"reasoning_effort": "low"} if m.get("thinking") else {}
        title = str(m.get("displayName") or name)
        found.append(CloudModel(p, name, title, _tokens(m.get("inputTokenLimit")), tuning=tuning))
    return sorted(found, key=lambda m: m.title)


def _per_million(pricing: dict) -> str:
    try:
        cost = [float(pricing[k]) * 1_000_000 for k in ("prompt", "completion")]
    except (KeyError, TypeError, ValueError):
        return ""
    if min(cost) < 0:
        return "price varies"
    return "free" if not any(cost) else " / ".join(f"${c:,.2f}" for c in cost) + " per 1M tokens"


def _openrouter_tuning(m: dict) -> dict:
    can = _dict(m.get("reasoning"))
    if not can:
        return {}
    efforts = can.get("supported_efforts")
    if isinstance(efforts, list):
        low = next((e for e in ("none", "minimal", "low") if e in efforts), None)
        return {"reasoning": {"effort": low}} if low else {}
    return {} if can.get("mandatory") else {"reasoning": {"enabled": False}}


def _openrouter(client: httpx.Client, p: Provider, key: str) -> list[CloudModel]:
    _get(client, p, key, "/api/v1/key")  # the list below is public, so it says nothing about the key
    found = []
    for m in _rows(_get(client, p, key, "/api/v1/models"), "data"):
        if not m.get("id") or _dict(m.get("architecture")).get("output_modalities") != ["text"]:
            continue
        found.append(
            CloudModel(
                p,
                str(m["id"]),
                str(m.get("name") or m["id"]),
                _tokens(m.get("context_length")),
                _per_million(_dict(m.get("pricing"))),
                tuning=_openrouter_tuning(m),
                tools="tools" in (m.get("supported_parameters") or []),
            )
        )
    return sorted(found, key=lambda m: m.title.lower())


_LISTS = {"anthropic": _anthropic, "openai": _openai, "google": _google, "openrouter": _openrouter}


def find_models(p: Provider, key: str) -> list[CloudModel]:
    """The chat models this key can use, the one to start with first. Raises ChatError when the
    provider does not accept the key."""
    try:
        with _client(LIST_TIMEOUT) as client:
            found = _LISTS[p.id](client, p, key)
    except httpx.HTTPError as exc:
        raise _unreachable(p, exc) from exc
    return sorted(found, key=lambda m: m.name != p.first)


# -- chat ----------------------------------------------------------------------------------------


def _request(
    model: CloudModel,
    key: str,
    messages: list[dict],
    max_tokens: int,
    tuned: bool,
    tools: Sequence[dict] = (),
    last: bool = False,
) -> tuple[str, dict[str, str], dict]:
    p = model.provider
    headers = _headers(p, key)
    body: dict = {"model": model.name, "stream": True, **(model.tuning if tuned else {})}
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    rest = [m for m in messages if m.get("role") != "system"]
    if p.id == "anthropic":
        if "fallbacks" in body:
            headers["anthropic-beta"] = FALLBACK_BETA
        body.update(system=system, messages=rest)
        body["max_tokens"] = min(max_tokens, model.max_output or max_tokens)
        if tools:
            body["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                for t in tools
            ]
            body["tool_choice"] = {"type": "none" if last else "auto"}
        return f"{p.base}/v1/messages", headers, body
    if p.id == "openai":
        body.update(instructions=system, input=rest, max_output_tokens=max_tokens)
        body["store"] = False  # OpenAI keeps every answer in its log unless told not to
        if tools:
            # strict wants every argument to be required, and "contains" is not
            body["tools"] = [{"type": "function", **t, "strict": False} for t in tools]
            body["tool_choice"] = "none" if last else "auto"
        return f"{p.base}/v1/responses", headers, body
    body["messages"] = messages
    if tools:
        body["tools"] = functions(tools)
        body["tool_choice"] = "none" if last else "auto"
    if p.id == "openrouter":
        body["max_tokens"] = max_tokens
        return f"{p.base}/api/v1/chat/completions", headers, body
    body["max_completion_tokens"] = max_tokens
    body["stream_options"] = {"include_usage": True}
    return f"{p.base}/v1beta/openai/chat/completions", headers, body


def answers(model: CloudModel, turn: Turn, texts: list[str]) -> list[dict]:
    """The results of the lookups in ``turn``, as messages to send after it."""
    pairs = list(zip(turn.calls, texts, strict=True))
    if model.provider.id == "anthropic":
        return [
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": c.id, "content": t} for c, t in pairs],
            }
        ]
    if model.provider.id == "openai":
        return [{"type": "function_call_output", "call_id": c.id, "output": t} for c, t in pairs]
    return [{"role": "tool", "tool_call_id": c.id, "content": t} for c, t in pairs]


def _another(served, name: str) -> bool:
    """A different model answered, not just a dated or shortened name of the same one."""
    served = str(served or "")
    return bool(served) and not served.startswith(name) and not name.startswith(served)


def _claude_turn(blocks: list[dict]) -> Turn:
    """Claude's turn, to send back as it came: its reasoning is signed and goes with its lookups.

    When another model took over halfway, only the text may be kept of what came before.
    """
    switch = max((n for n, b in enumerate(blocks) if b.get("type") == "fallback"), default=-1)
    calls, sent = [], []
    for n, b in enumerate(blocks):
        raw = b.pop("json", "")
        if b.get("type") == "text" and not b.get("text"):
            continue  # Claude may write an empty one, and refuses it when it comes back
        if n < switch and b.get("type") not in ("text", "fallback"):
            continue
        if b.get("type") == "tool_use":
            args = read_args(raw) if raw else _dict(b.get("input"))
            b["input"] = args or {}
            calls.append(Call(str(b.get("id")), str(b.get("name")), args))
        sent.append(b)
    return Turn(calls, [{"role": "assistant", "content": sent}])


def _read_claude(model: CloudModel, key: str, events: Iterator[dict]) -> Iterator[tuple[str, object]]:
    sent = wrote = 0
    reason = ""
    blocks: dict[int, dict] = {}  # what it wrote so far, by the number of the block
    for d in events:
        kind = d.get("type")
        if kind == "error":
            raise _refused(model.provider, key, 200, *_error_of(d), title=model.title)
        if kind == "message_start":
            msg = _dict(d.get("message"))
            sent = _tokens(_dict(msg.get("usage")).get("input_tokens")) or 0
            if _another(msg.get("model"), model.name):
                yield "by", str(msg["model"])
        elif kind == "content_block_start":
            block = dict(_dict(d.get("content_block")))
            blocks[d.get("index", len(blocks))] = block
            if block.get("type") == "thinking":
                yield "thinking", ""
            elif block.get("type") == "fallback":
                yield "by", str(_dict(block.get("to")).get("model") or "another model")
        elif kind == "content_block_delta":
            delta = _dict(d.get("delta"))
            block = blocks.setdefault(d.get("index", 0), {"type": "text"})
            part = {
                "text_delta": ("text", "text"),
                "thinking_delta": ("thinking", "thinking"),
                "signature_delta": ("signature", "signature"),
                "input_json_delta": ("partial_json", "json"),
            }.get(str(delta.get("type")))
            if part:
                block[part[1]] = str(block.get(part[1]) or "") + str(delta.get(part[0]) or "")
            if delta.get("type") == "text_delta" and delta.get("text"):
                yield "text", str(delta["text"])
        elif kind == "message_delta":
            reason = str(_dict(d.get("delta")).get("stop_reason") or reason)
            usage = _dict(d.get("usage"))
            sent = _tokens(usage.get("input_tokens")) or sent
            wrote = _tokens(usage.get("output_tokens")) or wrote
        elif kind == "message_stop":
            if reason == "refusal":
                yield "reset", ""
                raise ChatError(
                    f"{model.title} declined to answer that. Word it differently, or pick another model."
                )
            yield "usage", (sent, wrote)
            if reason == "tool_use":
                yield "calls", _claude_turn([blocks[n] for n in sorted(blocks)])
            else:
                cut = reason in ("max_tokens", "model_context_window_exceeded")
                yield "end", "length" if cut else "stop"
            return


def _read_responses(model: CloudModel, key: str, events: Iterator[dict]) -> Iterator[tuple[str, object]]:
    items: list[dict] = []  # everything it wrote, reasoning included, to send back after a lookup
    declined = False
    for d in events:
        kind = str(d.get("type") or "")
        if kind == "error":
            raise _refused(model.provider, key, 200, *_error_of({"error": d}), title=model.title)
        resp = _dict(d.get("response"))
        if kind == "response.created" and _another(resp.get("model"), model.name):
            yield "by", str(resp["model"])
        elif kind == "response.output_item.added" and _dict(d.get("item")).get("type") == "reasoning":
            yield "thinking", ""
        elif kind == "response.output_text.delta" and d.get("delta"):
            yield "text", str(d["delta"])
        elif kind == "response.refusal.delta":
            declined = True
        elif kind == "response.output_item.done":
            items.append(_dict(d.get("item")))
        elif kind == "response.failed":
            raise _refused(model.provider, key, 200, *_error_of(resp), title=model.title)
        elif kind in ("response.completed", "response.incomplete"):
            why = str(_dict(resp.get("incomplete_details")).get("reason") or "")
            if declined or why == "content_filter":
                yield "reset", ""
                raise ChatError(
                    f"{model.title} declined to answer that. Word it differently, or pick another model."
                )
            usage = _dict(resp.get("usage"))
            yield "usage", (_tokens(usage.get("input_tokens")) or 0, _tokens(usage.get("output_tokens")) or 0)
            calls = [
                Call(str(i.get("call_id")), str(i.get("name")), read_args(i.get("arguments")))
                for i in items
                if i.get("type") == "function_call"
            ]
            if calls and kind == "response.completed":
                yield "calls", Turn(calls, items)
            else:
                yield "end", "stop" if kind == "response.completed" else "length"
            return


def _add_reasoning(kept: list[dict], pieces) -> None:
    """OpenRouter wants a model's reasoning back with its lookups, put together from its pieces."""
    for piece in pieces if isinstance(pieces, list) else []:
        piece = _dict(piece)
        have = kept[-1] if kept else {}
        if any(have.get(k) != piece.get(k) for k in ("type", "index")):
            kept.append(dict(piece))
            continue
        for k, v in piece.items():
            grows = k in ("text", "summary", "data") and isinstance(v, str)
            if v is not None:
                have[k] = str(have.get(k) or "") + v if grows else v


def _read_openai(model: CloudModel, key: str, events: Iterator[dict]) -> Iterator[tuple[str, object]]:
    think = ThinkFilter()  # some of the models on OpenRouter write their reasoning into the answer
    wants = ToolCalls()
    reasoning: list[dict] = []
    usage: tuple[int, int] | None = None
    reason = by = said = ""
    for d in events:
        if d.get("error"):
            raise _refused(model.provider, key, 200, *_error_of(d), title=model.title)
        if not by and _another(d.get("model"), model.name):
            by = str(d["model"])
            yield "by", by
        if isinstance(d.get("usage"), dict):
            u = d["usage"]
            usage = (_tokens(u.get("prompt_tokens")) or 0, _tokens(u.get("completion_tokens")) or 0)
        choice = next(iter(_rows(d, "choices")), {})
        delta = _dict(choice.get("delta"))
        if delta.get("reasoning") or delta.get("reasoning_details") or delta.get("reasoning_content"):
            yield "thinking", ""
        _add_reasoning(reasoning, delta.get("reasoning_details"))
        wants.feed(delta.get("tool_calls"))
        if isinstance(delta.get("content"), str) and delta["content"]:
            for kind, text in think.feed(delta["content"]):
                said = said + text if kind == "text" else "" if kind == "reset" else said
                yield kind, text
        reason = str(choice.get("finish_reason") or reason)
        if d.get("done") is True:
            break
    if not reason:
        return  # cut off
    if reason in ("content_filter", "error"):
        yield "reset", ""
        raise ChatError(
            f"{model.label} stopped the answer. Word the question differently, or pick another model."
        )
    yield from think.flush()
    if usage:
        yield "usage", usage
    if wants.rows and reason != "length":  # cut off in the middle of a request
        yield "calls", wants.turn(said or None, **({"reasoning_details": reasoning} if reasoning else {}))
    else:
        yield "end", "length" if reason == "length" else "stop"


def _sse(resp: httpx.Response, stop: threading.Event | None) -> Iterator[dict]:
    for line in resp.iter_lines():
        if stop is not None and stop.is_set():
            return
        try:
            d = _openai_event(line)
        except ValueError:
            continue
        if d:
            yield d


_READ = {"anthropic": _read_claude, "openai": _read_responses}
_untuned: set[str] = set()  # models that answered only without the optional settings
_toolless: set[str] = set()  # models that answered only without lookups


def takes_tools(model: CloudModel) -> bool:
    return model.tools and model.id not in _toolless


def stream_chat(
    model: CloudModel,
    key: str,
    messages: list[dict],
    *,
    max_tokens: int,
    stop: threading.Event | None = None,
    tools: Sequence[dict] = (),
    last: bool = False,
) -> Iterator[tuple[str, object]]:
    """The answer as it is written, like ask.local.stream_chat, plus ("by", name) when another
    model answered and ("usage", (tokens sent, tokens written)) before the end.

    A model's ``tuning`` and the lookups are optional: effort settings differ between models and
    change over time, Claude's fallback is a beta, and not every model takes ``tools``. When a
    request with them is refused as invalid, the question is sent again without them.
    """
    if stop is not None and stop.is_set():  # stopped during a lookup: the next request would cost money
        return
    p = model.provider
    read = _READ.get(p.id, _read_openai)
    tuned = bool(model.tuning) and model.id not in _untuned
    # once a lookup was made, a request without them would be refused for the ones it mentions
    begun = any(m.get("role") not in ("system", "user", "assistant") for m in messages) or any(
        not isinstance(m.get("content"), str) for m in messages
    )
    if not takes_tools(model):
        tools = ()
    dropped: list[set[str]] = []
    try:
        with _client(SILENCE_TIMEOUT) as client:
            while True:
                url, headers, body = _request(model, key, messages, max_tokens, tuned, tools, last)
                with client.stream("POST", url, headers=headers, json=body) as resp:
                    if resp.status_code != 200:
                        resp.read()
                        kind, why = _error_in(resp)
                        optional = resp.status_code == 400 and not _bad_key(400, why)
                        names_tools = bool(re.search(r"\btools?\b|tool_|function", why, re.IGNORECASE))
                        # OpenRouter answers 404 when nobody runs the model with tools
                        blamed = names_tools and (optional or resp.status_code == 404)
                        if tools and not begun and (blamed or (optional and not tuned)):
                            log.info("%s refused lookups for %s: trying without", p.label, model.name)
                            tools = ()
                            dropped.append(_toolless)
                            continue
                        if optional and tuned:
                            log.info("%s refused the settings for %s: trying without", p.label, model.name)
                            tuned = False
                            dropped.append(_untuned)
                            continue
                        raise _refused(p, key, resp.status_code, kind, why, model.title)
                    for without in dropped:
                        without.add(model.id)
                    for event in read(model, key, _sse(resp, stop)):
                        yield event
                        if event[0] in ("end", "calls"):
                            return
                    if stop is not None and stop.is_set():
                        return
                    raise ChatError(f"{p.label} stopped in the middle of the answer. Ask again.")
    except httpx.HTTPError as exc:
        raise _unreachable(p, exc) from exc
