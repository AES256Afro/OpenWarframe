"""Questions about your account, answered by a language model running on this computer.

``local`` finds a loaded model (LM Studio, Ollama, llama.cpp) and talks to it; ``facts`` picks
what to tell it about the account. The app's glue is ``app/ask.py``.
"""

from .facts import Facts, NameIndex, build_facts
from .local import ChatError, LocalModel, Server, find_servers, stream_chat

__all__ = [
    "ChatError",
    "Facts",
    "LocalModel",
    "NameIndex",
    "Server",
    "build_facts",
    "find_servers",
    "stream_chat",
]
