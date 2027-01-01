"""実commitと別接続を使うJob競合テスト。SAVEPOINTだけでは再現できない競合を検査。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.gtfs.loader.importer import GtfsImporter
from app.integrations import http_fetcher
from app.integrations.storage import FileStore
from app.jobs import tasks
from app.models import AuditLog, Dataset, Job, Project, Stop, User
from app.repositories.gtfs_purge import clear_gtfs_data
from app.services import import_service, job_service
from tests.conftest import requires_db
from tests.gtfs_helpers import build_zip, make_zip

pytestmark = requires_db


@dataclass
class CommittedImport:
    sessions: sessionmaker[Session]
    project_id: int
    dataset_id: int
    job_id: int
    original_path: Path
    incoming_path: Path


@pytest.fixture
def committed_import(
    _prepared_database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[CommittedImport]:
    # このfixtureだけは外側トランザクションで戻せない。専用DBを強制し、finallyで回収。
    assert (make_url(_prepared_database).database or "").endswith("_test")
    engine = create_engine(
        _prepared_database,
        connect_args={"options": "-c lock_timeout=1000 -c statement_timeout=5000"},
    )
    sessions = sessionmaker(engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setenv("FILE_STORE_PATH", str(tmp_path / "store"))
    get_settings.cache_clear()
    monkeypatch.setattr("app.db.get_session_factory", lambda: sessions)
    monkeypatch.setattr(import_service, "vacuum_analyze_after_import", lambda: None)
    project_id: int | None = None
    try:
        with sessions.begin() as db:
            project = Project(name=f"concurrency-{uuid4().hex}")
            db.add(project)
            db.flush()
            project_id = project.id
            dataset = Dataset(
                project_id=project.id,
                name="feed",
                source_type="upload",
                status="importing",
                validation_profile="gtfs_jp_4",
                source_url="https://example.com/feed.zip",
            )
            db.add(dataset)
            db.flush()
            db.add(Stop(dataset_id=dataset.id, stop_id="ORIGINAL", stop_name="Original"))
            store = FileStore()
            relative = store.original_zip_path(dataset.id, "feed.zip", generation="old")
            original_path = store.path_of(relative)
            make_zip(original_path, {"stops.txt": "stop_id,stop_name\nORIGINAL,Original\n"})
            dataset.original_file_path = relative
            incoming_path = build_zip("mini_feed_jp4", tmp_path / "incoming.zip")
            job = Job(
                type="IMPORT_ZIP",
                status="queued",
                dataset_id=dataset.id,
                project_id=project.id,
                params={"temp_path": str(incoming_path), "filename": "feed.zip", "replace": True},
            )
            db.add(job)
            db.flush()
            fixture = CommittedImport(
                sessions, project.id, dataset.id, job.id, original_path, incoming_path
            )
        yield fixture
    finally:
        if project_id is not None:
            with sessions.begin() as db:
                for dataset_id in db.scalars(
                    select(Dataset.id).where(Dataset.project_id == project_id)
                ):
                    clear_gtfs_data(db, dataset_id)
                db.execute(delete(AuditLog).where(AuditLog.project_id == project_id))
                db.execute(delete(Dataset).where(Dataset.project_id == project_id))
                db.execute(delete(Project).where(Project.id == project_id))
        engine.dispose()


@pytest.mark.parametrize("source", ["zip", "url"])
@pytest.mark.parametrize("cancel", [False, True])
def test_import_progress_and_cancel_across_connections(
    committed_import: CommittedImport, monkeypatch: pytest.MonkeyPatch, source: str, cancel: bool
) -> None:
    fixture = committed_import
    original_bytes = fixture.original_path.read_bytes()
    incoming_bytes = fixture.incoming_path.read_bytes()
    task = tasks.import_gtfs_zip
    if source == "url":
        with fixture.sessions.begin() as db:
            job = db.get(Job, fixture.job_id)
            assert job is not None
            job.type = "IMPORT_URL"

        def download(url: str, destination: Path) -> SimpleNamespace:
            destination.write_bytes(incoming_bytes)
            return SimpleNamespace(path=destination, filename="feed.zip", url=url, final_url=url)

        monkeypatch.setattr(http_fetcher, "download_gtfs_zip", download)
        task = tasks.download_and_import_gtfs

    original_loader = GtfsImporter._load_stops
    observations: list[int] = []

    def observe(importer: GtfsImporter) -> None:
        with fixture.sessions.begin() as reader:
            job = reader.get(Job, fixture.job_id)
            assert job is not None
            assert job.status == "running"
            assert job.progress > 0, "本体のcommit前にも進捗は別接続から見えること"
            observations.append(job.progress)
            assert list(
                reader.scalars(select(Stop.stop_id).where(Stop.dataset_id == fixture.dataset_id))
            ) == ["ORIGINAL"]
            if cancel:
                assert job_service.request_cancel(reader, job)
        # 本体が動作中の重複配送は、取消の有無にかかわらず状態を変更しない。
        assert task(fixture.job_id) == {"error": "already_terminal_or_running"}
        with fixture.sessions() as reader:
            job = reader.get(Job, fixture.job_id)
            dataset = reader.get(Dataset, fixture.dataset_id)
            assert job is not None and job.status == "running"
            assert job.cancel_requested == cancel
            assert dataset is not None and dataset.status == "importing"
        original_loader(importer)

    monkeypatch.setattr(GtfsImporter, "_load_stops", observe)
    task(fixture.job_id)
    assert observations, "実Loaderのチェックポイントまで処理が進むこと"
    with fixture.sessions() as reader:
        job = reader.get(Job, fixture.job_id)
        dataset = reader.get(Dataset, fixture.dataset_id)
        assert job is not None and dataset is not None
        assert job.status == ("canceled" if cancel else "completed")
        ids = list(
            reader.scalars(select(Stop.stop_id).where(Stop.dataset_id == fixture.dataset_id))
        )
        if cancel:
            assert ids == ["ORIGINAL"]
            assert fixture.original_path.read_bytes() == original_bytes
            assert dataset.status == "import_failed"
        else:
            assert len(ids) == 4 and "ORIGINAL" not in ids
            assert dataset.original_file_path is not None
            assert FileStore().path_of(dataset.original_file_path).read_bytes() == incoming_bytes


def test_progress_does_not_reopen_terminal_job(committed_import: CommittedImport) -> None:
    fixture = committed_import
    with fixture.sessions.begin() as db:
        job = db.get(Job, fixture.job_id)
        assert job is not None
        job.status = "completed"
        job.progress = 100
        job.step = None
    job_service.report_progress(fixture.job_id, step="stale update", percent=10)
    with fixture.sessions() as db:
        job = db.get(Job, fixture.job_id)
        assert job is not None
        assert (job.status, job.progress, job.step) == ("completed", 100, None)


def test_only_one_connection_can_start_job(committed_import: CommittedImport) -> None:
    fixture = committed_import
    with fixture.sessions.begin() as first:
        assert job_service.try_start(first, fixture.job_id) is not None
    with fixture.sessions.begin() as second:
        assert job_service.try_start(second, fixture.job_id) is None


@dataclass
class EditableDataset:
    sessions: sessionmaker[Session]
    project_id: int
    dataset_id: int
    user_id: int


@pytest.fixture
def editable_dataset(_prepared_database: str) -> Iterator[EditableDataset]:
    assert (make_url(_prepared_database).database or "").endswith("_test")
    engine = create_engine(
        _prepared_database,
        connect_args={"options": "-c lock_timeout=1000 -c statement_timeout=5000"},
    )
    sessions = sessionmaker(engine, expire_on_commit=False, autoflush=False)
    project_id: int | None = None
    user_id: int | None = None
    try:
        with sessions.begin() as db:
            user = User(
                username=f"import-guard-{uuid4().hex}",
                email=f"import-guard-{uuid4().hex}@example.test",
                password_hash="not-used",
                role="editor",
                is_active=True,
                is_system_admin=True,
            )
            db.add(user)
            db.flush()
            user_id = user.id
            project = Project(name=f"import-guard-{uuid4().hex}")
            db.add(project)
            db.flush()
            project_id = project.id
            dataset = Dataset(
                project_id=project.id,
                name="feed",
                source_type="upload",
                status="created",
                validation_profile="gtfs_jp_4",
            )
            db.add(dataset)
            db.flush()
            dataset_id = dataset.id
        yield EditableDataset(
            sessions=sessions,
            project_id=project_id,
            dataset_id=dataset_id,
            user_id=user_id,
        )
    finally:
        if project_id is not None:
            with sessions.begin() as db:
                db.execute(delete(Dataset).where(Dataset.project_id == project_id))
                db.execute(delete(Project).where(Project.id == project_id))
                db.execute(delete(AuditLog).where(AuditLog.user_id == user_id))
                if user_id is not None:
                    db.execute(delete(User).where(User.id == user_id))
        engine.dispose()


def test_prepare_import_is_serialized_with_nowait_lock(editable_dataset: EditableDataset) -> None:
    from app.errors import ConflictError
    from app.models.user import User

    fixture = editable_dataset
    with fixture.sessions() as first:
        dataset_first = first.get(Dataset, fixture.dataset_id)
        actor_first = first.get(User, fixture.user_id)
        assert dataset_first is not None and actor_first is not None
        job = import_service.prepare_import(
            first,
            dataset_first,
            actor=actor_first,
            source_type="upload",
            temp_path="upload-feed.zip",
            original_filename="feed.zip",
        )
        assert job.dataset_id == fixture.dataset_id

        # 先行トランザクションが行ロックを持ったまま別接続で受け付けると、
        # 待たずに 409 DATASET_BUSY になる。
        with fixture.sessions() as second:
            dataset_second = second.get(Dataset, fixture.dataset_id)
            actor_second = second.get(User, fixture.user_id)
            assert dataset_second is not None and actor_second is not None
            with pytest.raises(ConflictError) as exc_info:
                import_service.prepare_import(
                    second,
                    dataset_second,
                    actor=actor_second,
                    source_type="upload",
                    temp_path="upload-feed2.zip",
                    original_filename="feed2.zip",
                )
            assert exc_info.value.code == "DATASET_BUSY"
            second.rollback()
        first.commit()

    with fixture.sessions() as third:
        dataset_third = third.get(Dataset, fixture.dataset_id)
        actor_third = third.get(User, fixture.user_id)
        assert dataset_third is not None and actor_third is not None
        with pytest.raises(ConflictError) as exc_info:
            import_service.prepare_import(
                third,
                dataset_third,
                actor=actor_third,
                source_type="upload",
                temp_path="upload-feed3.zip",
                original_filename="feed3.zip",
            )
        assert exc_info.value.code == "DATASET_BUSY"
        third.rollback()

    with fixture.sessions() as check:
        jobs = check.scalars(select(Job).where(Job.dataset_id == fixture.dataset_id)).all()
        assert len(jobs) == 1


def test_repository_import_keeps_revision_role_after_locking(
    editable_dataset: EditableDataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.models.user import User
    from app.services import feed_registry_service

    class FakeRegistry:
        name = "fake"

        def get_feed(self, organization_id: str, feed_id: str, rid: str = "current") -> object:
            return SimpleNamespace(
                key=f"{organization_id}:{feed_id}",
                download_url="https://example.com/feed.zip",
                is_expired=lambda today: False,
            )

    monkeypatch.setattr(feed_registry_service, "get_feed_registry", lambda name: FakeRegistry())
    monkeypatch.setattr(
        feed_registry_service,
        "validate_url",
        lambda url: SimpleNamespace(hostname="example.com"),
    )

    fixture = editable_dataset
    with fixture.sessions() as session:
        dataset = session.get(Dataset, fixture.dataset_id)
        actor = session.get(User, fixture.user_id)
        assert dataset is not None and actor is not None
        feed_registry_service.start_import(
            session,
            dataset,
            registry_name="fake",
            organization_id="org",
            feed_id="feed",
            replace=True,
            actor=actor,
            revision_role="post_revision",
        )
        session.commit()

    with fixture.sessions() as check:
        saved = check.get(Dataset, fixture.dataset_id)
        assert saved is not None
        assert saved.revision_role == "post_revision"
        assert saved.updated_by == fixture.user_id


def test_cancel_poll_does_not_discard_pending_changes(committed_import: CommittedImport) -> None:
    fixture = committed_import
    with fixture.sessions() as db:
        dataset = db.get(Dataset, fixture.dataset_id)
        assert dataset is not None
        dataset.description = "unsaved edit"
        assert not job_service.is_cancelled(db, fixture.job_id)
        assert dataset.description == "unsaved edit"
        assert dataset in db.dirty


@pytest.mark.parametrize("fail", [False, True])
def test_cli_commits_job_before_import_and_finishes_it(
    committed_import: CommittedImport, monkeypatch: pytest.MonkeyPatch, fail: bool
) -> None:
    from app.seed import import_gtfs

    fixture = committed_import
    with fixture.sessions() as db:
        project = db.get(Project, fixture.project_id)
        assert project is not None
        project_name = project.name
    original_loader = GtfsImporter._load_stops
    seen: list[int] = []

    def observe(importer: GtfsImporter) -> None:
        with fixture.sessions() as reader:
            job = reader.scalars(
                select(Job).where(Job.project_id == fixture.project_id, Job.id != fixture.job_id)
            ).one()
            assert job.status == "running"
            assert job.progress > 0
            seen.append(job.id)
        if fail:
            raise OSError("simulated CLI import failure")
        original_loader(importer)

    monkeypatch.setattr(GtfsImporter, "_load_stops", observe)
    result = import_gtfs.main(
        ["--project", project_name, "--dataset", "cli", str(fixture.incoming_path)]
    )
    assert result == (1 if fail else 0)
    assert seen
    with fixture.sessions() as db:
        job = db.get(Job, seen[0])
        assert job is not None
        dataset = db.get(Dataset, job.dataset_id)
        assert dataset is not None
        assert job.status == ("failed" if fail else "completed")
        assert dataset.status != "importing"


def test_cancel_before_final_commit_preserves_original(
    committed_import: CommittedImport, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typing import Any

    fixture = committed_import
    original_bytes = fixture.original_path.read_bytes()
    record = import_service.audit_service.record
    canceled: list[int] = []

    def cancel_after_audit(*args: Any, **kwargs: Any) -> Any:
        result = record(*args, **kwargs)
        if kwargs.get("action") == "IMPORT":
            with fixture.sessions.begin() as requester:
                job = requester.get(Job, fixture.job_id)
                assert job is not None
                assert job_service.request_cancel(requester, job)
                canceled.append(job.id)
        return result

    monkeypatch.setattr(import_service.audit_service, "record", cancel_after_audit)
    tasks.import_gtfs_zip(fixture.job_id)

    assert canceled == [fixture.job_id]
    with fixture.sessions() as reader:
        job = reader.get(Job, fixture.job_id)
        dataset = reader.get(Dataset, fixture.dataset_id)
        assert job is not None and job.status == "canceled"
        assert dataset is not None
        assert list(reader.scalars(select(Stop.stop_id).where(Stop.dataset_id == dataset.id))) == [
            "ORIGINAL"
        ]
        assert fixture.original_path.read_bytes() == original_bytes
        new_path = FileStore().path_of(
            FileStore().original_zip_path(dataset.id, "feed.zip", generation=str(job.id))
        )
        assert not new_path.exists()


def test_final_commit_serializes_with_cancel(committed_import: CommittedImport) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    fixture = committed_import
    with fixture.sessions.begin() as start:
        assert job_service.try_start(start, fixture.job_id) is not None
    with fixture.sessions.begin() as owner:
        assert not job_service.is_cancelled(owner, fixture.job_id, for_update=True)
        # 確定直前のロック中に別接続の取消が割り込まないことを短い待機上限で確認。
        with fixture.sessions() as requester:
            requester.execute(text("SET LOCAL lock_timeout = '100ms'"))
            job = requester.get(Job, fixture.job_id)
            assert job is not None
            with pytest.raises(OperationalError) as exc:
                job_service.request_cancel(requester, job)
            assert getattr(exc.value.orig, "sqlstate", None) == "55P03"
            requester.rollback()
        job = owner.get(Job, fixture.job_id)
        assert job is not None
        job_service.mark_completed(owner, job, {})
    with fixture.sessions.begin() as requester:
        job = requester.get(Job, fixture.job_id)
        assert job is not None
        assert not job_service.request_cancel(requester, job)
        requester.refresh(job)
        assert job.status == "completed" and not job.cancel_requested
