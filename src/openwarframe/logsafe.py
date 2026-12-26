"""Keep secrets out of log output.

The game-session inventory request carries the session key (``nonce``) in its URL, and
httpx logs every request URL at INFO level, which ``openwarframe -v`` turns on. People
paste ``-v`` output into bug reports, so the key is masked before any handler sees it.

Account ids (24 hex digits, in ``playerId=``/``accountId=`` or bare) are masked too: they
are not secret, but they tie a pasted log to a player. So are API keys for cloud models, which no
code here logs on purpose, but which a provider's error message can repeat.
"""

from __future__ import annotations

import logging
import re

# nonce=..., "nonce": "...", 'nonce': 123, and the same for the account id parameters
_SECRET = re.compile(r"""(?i)(\b(?:nonce|playerId|accountId)["']?\s*[=:]\s*["']?)[^&\s"'<>,;)}\]]+""")
# Anthropic, OpenAI and OpenRouter keys start with sk-, Google's with AIza or AQ.
_API_KEY = re.compile(r"\b(?:sk-[\w*-]{6,}|AIza[\w-]{10,}|AQ\.[\w-]{10,})|(?i:(?<=bearer )[^\s\"',]+)")
_HEX_ID = re.compile(r"(?i)\b[0-9a-f]{24}\b")
MASK = "<hidden>"
ID_MASK = "<id>"


def redact(text: str) -> str:
    text = _SECRET.sub(lambda m: m.group(1) + MASK, text)
    text = _API_KEY.sub(MASK, text)
    return _HEX_ID.sub(ID_MASK, text)


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001 - a broken format string is not ours to fix here
            return True
        clean = redact(msg)
        if clean != msg:
            record.msg, record.args = clean, None
        if record.exc_info and not record.exc_text:  # tracebacks quote URLs and ids too
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


_FILTER = RedactSecrets()


def install() -> None:
    """Mask secrets in httpx/httpcore records and in every root handler. Safe to call twice."""
    for name in ("httpx", "httpcore"):
        logger = logging.getLogger(name)
        if _FILTER not in logger.filters:
            logger.addFilter(_FILTER)
    for handler in logging.getLogger().handlers:
        if _FILTER not in handler.filters:
            handler.addFilter(_FILTER)
