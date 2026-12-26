"""Questions about your account, answered by a language model.

``local`` finds a model loaded on this computer (LM Studio, Ollama, llama.cpp) and talks to it;
``cloud`` does the same for a provider the player has an API key for, and ``keys`` keeps those keys
in the system's credential store. ``facts`` picks what to tell the model about the account, and
``lookups`` answers what the model asks for beyond that. The app's glue is ``app/ask.py``.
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
