"""Crash-safe file writes.

A plain ``write_text`` that is interrupted (crash, power loss, a second thread writing the
same file) leaves a truncated file behind, and several OpenWarframe files are read back on
every start. These helpers write to a unique temporary file in the same folder and then
swap it into place, so readers only ever see the old file or the complete new one.
"""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import time
from pathlib import Path

REPLACE_TRIES = 20
REPLACE_WAIT = 0.025  # seconds; 20 tries = up to half a second


def replace(
    src: str | os.PathLike, dst: str | os.PathLike, *, wait: float = REPLACE_TRIES * REPLACE_WAIT
) -> None:
    """``os.replace`` that waits out a reader holding ``dst`` open on Windows.

    Windows refuses to replace a file another thread or process has open (PermissionError),
    even for a moment's read. Readers here close their files quickly, so a short retry turns
    a lost write into a short wait. Other platforms replace open files without trouble.
    ``wait`` is how long to keep trying, in seconds.
    """
    deadline = time.monotonic() + wait
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() >= deadline:
                raise
            time.sleep(REPLACE_WAIT)


def atomic_write_bytes(path: Path, data: bytes) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return path


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> Path:
    return atomic_write_bytes(path, text.encode(encoding))
