"""Backup excludes DB operations and post-commit file deletion; lock failure releases admission."""

from pathlib import Path

import pytest

from app.config import get_settings
from app.errors import ServiceUnavailableError
from app.integrations.storage import FileStore
from app.ops.maintenance import backup_lock, operation


@pytest.fixture(autouse=True)
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FILE_STORE_PATH", str(tmp_path))
    get_settings.cache_clear()


def test_backup_blocks_new_operations_and_file_removal(tmp_path: Path) -> None:
    original = tmp_path / "original.zip"
    original.write_bytes(b"original")
    with backup_lock(timeout=0):
        with pytest.raises(ServiceUnavailableError), operation():
            pytest.fail("Admission must be blocked")
        with pytest.raises(ServiceUnavailableError):
            FileStore().delete("original.zip")
        assert original.read_bytes() == b"original"
    with operation():
        assert FileStore().delete("original.zip")


def test_backup_timeout_releases_admission() -> None:
    with operation(), pytest.raises(TimeoutError), backup_lock(timeout=0):
        pytest.fail("Must wait for active work")
    with operation():
        pass
    with backup_lock(timeout=0):
        pass


def test_backup_exception_releases_gate() -> None:
    with pytest.raises(OSError), backup_lock(timeout=0):
        raise OSError("dump failed")
    with operation():
        pass


def test_worker_retries_admission_failure() -> None:
    from app.services.job_lease import execution

    class Retried(Exception):
        pass

    class Task:
        def retry(self, **kwargs: object) -> None:
            assert kwargs["countdown"] == 30
            assert kwargs["max_retries"] is None
            raise Retried()

    @execution
    def task(self: Task) -> None:
        with operation():
            pytest.fail("Backup admission must reject work")

    with backup_lock(timeout=0), pytest.raises(Retried):
        task(Task())
