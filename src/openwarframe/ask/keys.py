"""API keys for cloud models, kept by the operating system.

They go in Windows Credential Manager or the macOS Keychain, never in a file of ours: config.toml
is plain text, and ``openwarframe backup`` copies it. The backend is named here instead of letting
keyring choose one, because other backends it may find keep passwords in plain files.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)

USER = "API key"
MAX_LENGTH = 500  # characters; Windows stores at most 1,280


class KeyStoreError(Exception):
    """The system refused. The message is written for the player."""


def _backend():
    if sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring

        store = WinVaultKeyring()
        store.persist = "local machine"  # the default follows a work account to other computers
        return store
    if sys.platform == "darwin":
        from keyring.backends.macOS import Keyring

        return Keyring()
    return None


def place() -> str:
    """Where keys are kept on this system; "" where there is no such place."""
    return {"win32": "Windows Credential Manager", "darwin": "the macOS Keychain"}.get(sys.platform, "")


def _service(owner: str) -> str:
    return f"OpenWarframe: {owner}"  # the name the player sees in Credential Manager or Keychain Access


def _failed(doing: str, exc: Exception) -> KeyStoreError:
    # the type only: what a backend puts in its messages is not ours to vouch for
    log.warning("could not %s an API key: %s", doing, type(exc).__name__)
    where = place()
    return KeyStoreError(f"{where[:1].upper()}{where[1:]} did not let OpenWarframe {doing} the key.")


def load(owner: str) -> str | None:
    store = _backend()
    if store is None:
        return None
    try:
        return store.get_password(_service(owner), USER) or None
    except Exception as exc:  # noqa: BLE001 - each backend has its own errors
        raise _failed("read", exc) from exc


def remove(owner: str) -> None:
    store = _backend()
    if store is None:
        return
    try:
        if store.get_password(_service(owner), USER) is not None:
            store.delete_password(_service(owner), USER)
    except Exception as exc:  # noqa: BLE001
        raise _failed("remove", exc) from exc


def save(owner: str, key: str) -> None:
    store = _backend()
    if store is None:
        raise KeyStoreError("OpenWarframe has no safe place to keep an API key on this system.")
    remove(owner)  # keyring's Windows backend would otherwise keep the old key under a second name
    try:
        store.set_password(_service(owner), USER, key)
    except Exception as exc:  # noqa: BLE001
        raise _failed("save", exc) from exc
