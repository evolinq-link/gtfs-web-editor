"""Cross-process backup gate shared by API, workers, CLI and file cleanup."""

from __future__ import annotations

import fcntl
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.config import get_settings
from app.errors import ServiceUnavailableError


def _root() -> Path:
    root = Path(get_settings().file_store_path)
    root.mkdir(parents=True, exist_ok=True)
    return root


@contextmanager
def operation(*, admission: bool = True) -> Iterator[None]:
    """Hold a shared file lock for the entire DB operation, including its commits."""
    root = _root()
    with (
        (root / ".backup-intent.lock").open("a") as intent,
        (root / ".backup.lock").open("a") as lock,
    ):
        try:
            if admission:
                fcntl.flock(intent, fcntl.LOCK_SH | fcntl.LOCK_NB)
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ServiceUnavailableError(
                "バックアップ中です。しばらくしてから再試行してください。"
            ) from exc
        finally:
            fcntl.flock(intent, fcntl.LOCK_UN)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


@contextmanager
def backup_lock(*, timeout: float = 120) -> Iterator[None]:
    root = _root()
    with (
        (root / ".backup-intent.lock").open("a") as intent,
        (root / ".backup.lock").open("a") as lock,
    ):
        # Reject another backup immediately. OS releases both locks even after process death.
        fcntl.flock(intent, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "Active operations did not drain before backup timeout"
                    ) from None
                time.sleep(0.1)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            fcntl.flock(intent, fcntl.LOCK_UN)


def main() -> None:
    with backup_lock(timeout=float(sys.argv[1]) if len(sys.argv) > 1 else 120):
        print("READY", flush=True)
        # Parent keeps stdin open through pg_dump, tar and verification.
        for command in sys.stdin:
            if command.strip() == "CHECK":
                print("LOCKED", flush=True)


if __name__ == "__main__":
    main()
