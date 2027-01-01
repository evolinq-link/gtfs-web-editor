"""Celery タスクの安全網（`_protect_import_job`）のテスト。

実際に踏んだ不具合の再現: 取り込みタスクは、`job_service.mark_running`
より前（担当ユーザーの参照など）で例外が起きると、個別の try/except を
一つも通らないまま終わっていた。その結果 Job は `queued`・Dataset は
`importing` のまま固まり、Dataset は安全のため削除もできなくなる。
ここでは「try/except に入る前で何かが例外を投げる」状況を
`job_service.mark_running` の差し替えで再現し、それでも Job・Dataset が
正しく失敗状態に戻ることを確認する。

**タスクは `session_scope()` で自前のセッションを開く。** `db_session`
フィクスチャは1テスト1コネクション・SAVEPOINTでロールバックする作りのため
（`conftest.py`）、タスクが素の `session_scope()` で別コネクションを開くと
このテストで作った行が見えない。そこで `app.jobs.tasks.session_scope` を
`db_session` を使う版に差し替える（`session_scope()` 本来の commit/rollback
の形はそのまま保つ）。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

import pytest
from sqlalchemy.orm import Session

from app.jobs import tasks
from app.models import Dataset, Job
from app.services import job_service
from tests.conftest import requires_db
from tests.factories import make_project

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    project = make_project(db_session, name="タスクの安全網")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="feed", source_type="upload", status="importing")
    db_session.add(ds)
    db_session.commit()
    return ds


@pytest.fixture(autouse=True)
def _use_test_session(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextlib.contextmanager
    def fake_session_scope() -> Iterator[Session]:
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    monkeypatch.setattr(tasks, "session_scope", fake_session_scope)


def _crash_mark_running(*args: object, **kwargs: object) -> None:
    raise RuntimeError("boom")


def test_import_zip_recovers_from_crash_before_try_except(
    db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = Job(
        type="IMPORT_ZIP",
        dataset_id=dataset.id,
        params={"temp_path": "/tmp/does-not-matter.zip", "filename": "feed.zip"},  # noqa: S108
    )
    db_session.add(job)
    db_session.commit()

    monkeypatch.setattr(job_service, "mark_running", _crash_mark_running)

    result = tasks.import_gtfs_zip(job.id)

    assert result == {"error": "RuntimeError"}
    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == "failed"
    assert job.error_code == "INTERNAL_ERROR"
    assert dataset.status == "import_failed"


def test_import_url_recovers_from_crash_before_try_except(
    db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset.source_url = "https://example.com/feed.zip"
    db_session.commit()

    job = Job(type="IMPORT_URL", dataset_id=dataset.id, params={})
    db_session.add(job)
    db_session.commit()

    monkeypatch.setattr(job_service, "mark_running", _crash_mark_running)

    result = tasks.download_and_import_gtfs(job.id)

    assert result == {"error": "RuntimeError"}
    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == "failed"
    assert dataset.status == "import_failed"
