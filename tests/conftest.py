from __future__ import annotations

import os
from pathlib import Path

import pytest

from openwarframe.ask import keys

REAL_KEY_STORE = keys._backend


class KeyStore:
    """Stands in for Credential Manager and the Keychain."""

    def __init__(self) -> None:
        self.kept: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, user: str) -> str | None:
        return self.kept.get((service, user))

    def set_password(self, service: str, user: str, key: str) -> None:
        self.kept[service, user] = key

    def delete_password(self, service: str, user: str) -> None:
        del self.kept[service, user]


@pytest.fixture(autouse=True)
def key_store(monkeypatch: pytest.MonkeyPatch) -> KeyStore:
    """Every test runs without the API keys saved on this computer, so none can use or change them."""
    store = KeyStore()
    monkeypatch.setattr(keys, "_backend", lambda: store)
    monkeypatch.setattr(keys, "place", lambda: "the test key store")
    return store


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OPENWARFRAME_HOME", str(tmp_path / "home"))
    return Path(os.environ["OPENWARFRAME_HOME"])
