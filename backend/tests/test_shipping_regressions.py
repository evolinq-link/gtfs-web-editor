"""出荷レビューの回帰テスト。修正後に満たすべき動作を検査する。

現在の不具合を xfail で隠さない。
DB は既存のテスト専用 DB + 外側トランザクションで隔離する。
Worker の commit は SAVEPOINT を確定するため、後続の rollback で
取り込み前のデータが戻るかを検証できる。原本は tmp_path に隔離する。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from kombu.exceptions import OperationalError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.feed_registry.base import RegistryFeed
from app.integrations.storage import FileStore
from app.jobs import tasks
from app.models import Dataset, GisImportBatch, Job, Stop
from app.services import feed_registry_service, import_service, job_service, validation_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project, make_user
from tests.gtfs_helpers import build_zip, make_zip, zip_bytes

pytestmark = requires_db


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FILE_STORE_PATH", str(tmp_path / "store"))
    get_settings.cache_clear()


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    project = make_project(db_session, name="出荷回帰テスト")
    db_session.add(project)
    db_session.flush()
    dataset = Dataset(
        project_id=project.id,
        name="既存フィード",
        source_type="upload",
        status="ready",
        validation_profile="gtfs_jp_4",
        export_target_spec="gtfs_jp_4",
        source_url="https://example.com/feed.zip",
    )
    db_session.add(dataset)
    db_session.flush()
    db_session.add(Stop(dataset_id=dataset.id, stop_id="ORIGINAL", stop_name="元の停留所"))
    store = FileStore()
    relative = store.original_zip_path(dataset.id, "feed.zip", generation="seed")
    path = store.path_of(relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    make_zip(path, {"stops.txt": "stop_id,stop_name\nORIGINAL,元の停留所\n"})
    dataset.original_file_path = relative
    dataset.original_filename = "feed.zip"
    db_session.commit()
    return dataset


@pytest.fixture
def worker_session(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextlib.contextmanager
    def scope() -> Iterator[Session]:
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    monkeypatch.setattr(tasks, "session_scope", scope)
    # テストの外側トランザクションと VACUUM の競合を避ける。
    monkeypatch.setattr(import_service, "vacuum_analyze_after_import", lambda: None)


def stop_ids(session: Session, dataset_id: int) -> list[str]:
    return list(
        session.scalars(
            select(Stop.stop_id).where(Stop.dataset_id == dataset_id).order_by(Stop.stop_id)
        )
    )


def upload_job(session: Session, dataset: Dataset, tmp_path: Path) -> Job:
    source = build_zip("mini_feed_jp4", tmp_path / "incoming.zip")
    job = Job(
        type="IMPORT_ZIP",
        dataset_id=dataset.id,
        project_id=dataset.project_id,
        params={"temp_path": str(source), "filename": "feed.zip", "replace": True},
    )
    session.add(job)
    dataset.status = "importing"
    session.commit()
    return job


@pytest.mark.parametrize("failure_stage", ["load_stops", "store_original"])
def test_failed_replace_preserves_previous_feed(
    db_session: Session,
    dataset: Dataset,
    tmp_path: Path,
    worker_session: None,
    monkeypatch: pytest.MonkeyPatch,
    failure_stage: str,
) -> None:
    """初期ロード失敗と全テーブル投入後の原本保存失敗の双方で旧版を保持する。"""
    assert dataset.original_file_path is not None
    original_path = FileStore().path_of(dataset.original_file_path)
    original_bytes = original_path.read_bytes()
    job = upload_job(db_session, dataset, tmp_path)
    fault = Mock(side_effect=OSError("simulated shipping review failure"))
    if failure_stage == "load_stops":
        monkeypatch.setattr(GtfsImporter, "_load_stops", fault)
    else:
        monkeypatch.setattr(FileStore, "move_into", fault)

    tasks.import_gtfs_zip(job.id)

    fault.assert_called_once()
    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == "failed"
    assert dataset.status != "importing"
    assert stop_ids(db_session, dataset.id) == ["ORIGINAL"], "失敗した置換が旧版を破壊した"
    assert original_path.read_bytes() == original_bytes


def test_successful_replace_publishes_new_feed(
    db_session: Session, dataset: Dataset, tmp_path: Path, worker_session: None
) -> None:
    """処理を一律拒否するだけでは回帰テストを満たせないことを保証する。"""
    job = upload_job(db_session, dataset, tmp_path)
    incoming = Path(job.params["temp_path"]).read_bytes()

    tasks.import_gtfs_zip(job.id)

    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == "completed"
    assert dataset.status != "importing"
    ids = stop_ids(db_session, dataset.id)
    assert len(ids) == 4
    assert "ORIGINAL" not in ids
    assert dataset.original_file_path is not None
    assert FileStore().path_of(dataset.original_file_path).read_bytes() == incoming


@pytest.mark.parametrize("initial_status", ["queued", "running"])
@pytest.mark.parametrize("job_type", ["IMPORT_ZIP", "IMPORT_URL", "VALIDATE", "EXPORT"])
def test_cancelled_job_does_not_start_work(
    db_session: Session,
    dataset: Dataset,
    tmp_path: Path,
    worker_session: None,
    monkeypatch: pytest.MonkeyPatch,
    initial_status: str,
    job_type: str,
) -> None:
    """取消済み/取消要求済みJobの重複配送側は本体を呼ばない。"""
    from app.integrations import http_fetcher
    from app.services import export_service

    # Export は実行者の存在も確認するため、有効な実行者を付ける。
    actor = make_user(db_session, username="cancel-owner", role="admin")
    job = upload_job(db_session, dataset, tmp_path)
    job.type = job_type
    job.created_by = actor.id
    job.status = initial_status
    dataset.status = "importing" if job_type.startswith("IMPORT") else "ready"
    db_session.commit()
    assert job_service.request_cancel(db_session, job)
    db_session.commit()

    work = Mock(side_effect=RuntimeError("cancelled job must not execute"))
    task = {
        "IMPORT_ZIP": tasks.import_gtfs_zip,
        "IMPORT_URL": tasks.download_and_import_gtfs,
        "VALIDATE": tasks.validate_dataset,
        "EXPORT": tasks.export_gtfs_zip,
    }[job_type]
    target, name = {
        "IMPORT_ZIP": (import_service, "run_import"),
        "IMPORT_URL": (http_fetcher, "download_gtfs_zip"),
        "VALIDATE": (validation_service, "validate_dataset"),
        "EXPORT": (export_service, "create_export"),
    }[job_type]
    monkeypatch.setattr(target, name, work)

    task(job.id)

    work.assert_not_called()
    db_session.refresh(job)
    db_session.refresh(dataset)
    if initial_status == "queued":
        assert job.status == "canceled"
        assert dataset.status != "importing"
    else:
        # 既にrunningなら本来のWorkerがrollbackしてから取消を確定する。
        assert job.status == "running"
        assert job.cancel_requested
        assert dataset.status == ("importing" if job_type.startswith("IMPORT") else "ready")
    assert stop_ids(db_session, dataset.id) == ["ORIGINAL"]


@pytest.mark.parametrize(
    "operation", ["upload", "url", "repository", "validation", "export", "gis_upload", "gis_fetch"]
)
def test_broker_failure_allows_retry(
    db_client: TestClient,
    db_session: Session,
    dataset: Dataset,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    """送信失敗が確定した場合は503、孤立した実行待ちを残さず再受付できる。"""
    from app.api.routers import imports

    login_as(db_client, db_session, username="broker-owner", role="admin")
    monkeypatch.setattr(
        imports,
        "validate_url",
        lambda url: SimpleNamespace(hostname="example.com", addresses=("93.184.216.34",)),
    )
    monkeypatch.setattr(feed_registry_service, "validate_url", imports.validate_url)
    feed = RegistryFeed(
        organization_id="review",
        organization_name="Review",
        feed_id="bus",
        feed_name="Bus",
        download_url="https://example.com/feed.zip",
    )
    registry = SimpleNamespace(name="gtfs_data_jp", get_feed=Mock(return_value=feed))
    monkeypatch.setattr(feed_registry_service, "get_feed_registry", lambda name: registry)
    monkeypatch.setattr(get_settings(), "reinfolib_api_key", "test-only-placeholder")
    task = {
        "upload": tasks.import_gtfs_zip,
        "url": tasks.download_and_import_gtfs,
        "repository": tasks.download_and_import_gtfs,
        "validation": tasks.validate_dataset,
        "export": tasks.export_gtfs_zip,
        "gis_upload": tasks.import_gis_layer,
        "gis_fetch": tasks.import_gis_layer,
    }[operation]
    enqueue = Mock(side_effect=OperationalError("simulated broker unavailable"))
    monkeypatch.setattr(task, "delay", enqueue)

    def send() -> Response:
        prefix = f"/api/datasets/{dataset.id}"
        if operation == "gis_upload":
            # 受付では ZIP 判定のみ。本体の Shapefile 検査は Worker の責務。
            return db_client.post(
                "/api/gis-layers/imports/upload",
                data={"layer_type": "school", "prefecture_code": "16"},
                files={"file": ("layer.zip", zip_bytes("mini_feed_jp4"), "application/zip")},
            )
        if operation == "gis_fetch":
            return db_client.post(
                "/api/gis-layers/imports/fetch",
                json={"layer_type": "school", "prefecture_code": "16"},
            )
        if operation == "upload":
            return db_client.post(
                f"{prefix}/import/upload",
                files={"file": ("feed.zip", zip_bytes("mini_feed_jp4"), "application/zip")},
            )
        path, payload = {
            "url": ("import/url", {"url": "https://example.com/feed.zip"}),
            "repository": ("import/repository", {"organization_id": "review", "feed_id": "bus"}),
            "validation": ("validation/runs", {}),
            "export": ("exports", {}),
        }[operation]
        return db_client.post(f"{prefix}/{path}", json=payload)

    response = send()

    enqueue.assert_called_once()
    db_session.expire_all()
    assert dataset.status != "importing", "キュー障害後もDatasetが操作不能"
    active = list(
        db_session.scalars(
            select(Job).where(
                Job.id == enqueue.call_args.args[0],
                Job.status.in_(("queued", "running")),
            )
        )
    )
    assert not active, "Workerに届かなかったJobが実行待ちとして孤立している"
    assert response.status_code == 503
    assert stop_ids(db_session, dataset.id) == ["ORIGINAL"]
    assert not list((FileStore().root / "tmp").glob("upload-*.zip"))
    assert not list((FileStore().root / "tmp").glob("gis-import-*.zip"))
    if operation.startswith("gis_"):
        failed_job = db_session.get(Job, enqueue.call_args.args[0])
        if failed_job is not None:
            batch = db_session.get(GisImportBatch, failed_job.params["batch_id"])
            assert batch is None or batch.status != "processing"

    monkeypatch.setattr(task, "delay", Mock())
    retried = send()
    assert retried.status_code == 202, retried.text


@pytest.mark.parametrize(
    "job_type", ["IMPORT_ZIP", "IMPORT_URL", "IMPORT_REPOSITORY", "IMPORT_GIS_LAYER"]
)
@pytest.mark.parametrize("initial_status", ["queued", "running"])
def test_cancel_api_cleans_up_without_worker(
    db_client: TestClient,
    db_session: Session,
    dataset: Dataset,
    tmp_path: Path,
    job_type: str,
    initial_status: str,
) -> None:
    login_as(db_client, db_session, username="cancel-api-owner", role="admin")
    job = upload_job(db_session, dataset, tmp_path)
    job.type = job_type
    job.status = initial_status
    batch = None
    if job_type == "IMPORT_GIS_LAYER":
        batch = GisImportBatch(
            layer_type="school",
            prefecture_code="16",
            source_filename="layer.zip",
            status="processing",
        )
        db_session.add(batch)
        db_session.flush()
        job.params = {**job.params, "batch_id": batch.id}
        job.project_id = None
        job.dataset_id = None
    db_session.commit()
    path = Path(job.params["temp_path"])

    response = db_client.post(f"/api/jobs/{job.id}/cancel")

    assert response.status_code == 202, response.text
    db_session.refresh(job)
    db_session.refresh(dataset)
    if initial_status == "queued":
        assert job.status == "canceled"
        if batch is None:
            assert dataset.status == "import_failed"
        else:
            db_session.refresh(batch)
            assert batch.status == "failed"
        if job_type in ("IMPORT_ZIP", "IMPORT_GIS_LAYER"):
            assert not path.exists()
        # 受付済みの取消をWorkerに届けなくても、同種の排他が解除済み。
        job_service.ensure_no_running(db_session, job_types=(job_type,), dataset_id=job.dataset_id)
    else:
        assert job.status == "running" and job.cancel_requested
        assert dataset.status == "importing"
        assert path.exists()
        if batch is not None:
            db_session.refresh(batch)
            assert batch.status == "processing"
    assert stop_ids(db_session, dataset.id) == ["ORIGINAL"]


@pytest.mark.parametrize("state", ["running", "completed", "failed", "canceled"])
@pytest.mark.parametrize(
    "job_type", ["IMPORT_ZIP", "IMPORT_URL", "VALIDATE", "EXPORT", "IMPORT_GIS_LAYER"]
)
def test_replayed_job_does_not_change_current_operation(
    db_session: Session,
    dataset: Dataset,
    tmp_path: Path,
    worker_session: None,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    job_type: str,
) -> None:
    job = upload_job(db_session, dataset, tmp_path)
    job.type = job_type
    job.status = state
    # runningの場合も、取消の確定は所有Workerに任せる。
    job.cancel_requested = state == "running"
    batch = None
    if job_type == "IMPORT_GIS_LAYER":
        batch = GisImportBatch(
            layer_type="school",
            prefecture_code="16",
            source_filename="layer.zip",
            status="processing",
        )
        db_session.add(batch)
        db_session.flush()
        job.params = {**job.params, "batch_id": batch.id}
        job.dataset_id = None
        job.project_id = None
    # 終端Jobの遅延再配送時は、Datasetを新たなImportが使っている場合もある。
    current = Job(
        type="IMPORT_ZIP",
        status="running",
        dataset_id=dataset.id,
        project_id=dataset.project_id,
        params={},
    )
    db_session.add(current)
    db_session.commit()
    before_version = dataset.version
    before_path = Path(job.params["temp_path"])
    original = FileStore().path_of(dataset.original_file_path or "missing").read_bytes()
    work = Mock(side_effect=AssertionError("replay must not call a business service"))
    monkeypatch.setattr(import_service, "run_import", work)
    monkeypatch.setattr(validation_service, "validate_dataset", work)
    monkeypatch.setattr("app.services.export_service.create_export", work)
    monkeypatch.setattr("app.integrations.http_fetcher.download_gtfs_zip", work)
    monkeypatch.setattr(tasks, "_run_gis_upload", work)
    task = {
        "IMPORT_ZIP": tasks.import_gtfs_zip,
        "IMPORT_URL": tasks.download_and_import_gtfs,
        "VALIDATE": tasks.validate_dataset,
        "EXPORT": tasks.export_gtfs_zip,
        "IMPORT_GIS_LAYER": tasks.import_gis_layer,
    }[job_type]

    assert task(job.id) == {"error": "already_terminal_or_running"}

    work.assert_not_called()
    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == state
    assert dataset.status == "importing" and dataset.version == before_version
    assert before_path.exists()
    assert FileStore().path_of(dataset.original_file_path or "missing").read_bytes() == original
    if batch is not None:
        db_session.refresh(batch)
        assert batch.status == "processing"


def test_cancel_old_queued_job_keeps_other_import_busy(
    db_client: TestClient,
    db_session: Session,
    dataset: Dataset,
    tmp_path: Path,
) -> None:
    login_as(db_client, db_session, username="cancel-old-owner", role="admin")
    old = upload_job(db_session, dataset, tmp_path)
    current = Job(
        type="IMPORT_URL",
        status="running",
        dataset_id=dataset.id,
        project_id=dataset.project_id,
        params={},
    )
    db_session.add(current)
    db_session.commit()
    response = db_client.post(f"/api/jobs/{old.id}/cancel")
    assert response.status_code == 202, response.text
    db_session.refresh(dataset)
    db_session.refresh(current)
    assert dataset.status == "importing"
    assert current.status == "running"


def test_cancel_api_keeps_upload_if_commit_fails(
    db_client: TestClient,
    db_session: Session,
    dataset: Dataset,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_as(db_client, db_session, username="cancel-commit-owner", role="admin")
    job = upload_job(db_session, dataset, tmp_path)
    path = Path(job.params["temp_path"])
    monkeypatch.setattr(
        db_session, "commit", Mock(side_effect=RuntimeError("simulated commit failure"))
    )

    response = db_client.post(f"/api/jobs/{job.id}/cancel")

    assert response.status_code == 500
    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == "queued"
    assert dataset.status == "importing"
    assert path.exists()


def test_cancel_api_survives_file_cleanup_failure(
    db_client: TestClient,
    db_session: Session,
    dataset: Dataset,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login_as(db_client, db_session, username="cancel-file-owner", role="admin")
    job = upload_job(db_session, dataset, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(
            Path, "unlink", Mock(side_effect=PermissionError("simulated cleanup failure"))
        )
        response = db_client.post(f"/api/jobs/{job.id}/cancel")

    assert response.status_code == 202, response.text
    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == "canceled"
    assert dataset.status == "import_failed"


def test_canceling_a_queued_import_restores_the_previous_status(
    db_client: TestClient, db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """中止は失敗ではない。データは元のままなので、受付時の状態へ戻す。

    `import_failed` にすると、概要画面が「直前の取り込みが失敗しました」と出していた。
    """
    login_as(db_client, db_session, username="cancel-restore-owner", role="admin")
    source = build_zip("mini_feed_jp4", tmp_path / "incoming.zip")
    actor = make_user(db_session, username="cancel-restore-actor", role="admin")
    job = import_service.prepare_import(
        db_session,
        dataset,
        actor=actor,
        source_type="upload",
        temp_path=str(source),
        original_filename="feed.zip",
    )
    db_session.commit()
    assert dataset.status == "importing"
    assert job.params["previous_status"] == "ready"

    response = db_client.post(f"/api/jobs/{job.id}/cancel")

    assert response.status_code == 202, response.text
    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == "canceled"
    assert dataset.status == "ready"


def test_canceling_a_running_import_restores_the_previous_status(
    db_session: Session,
    dataset: Dataset,
    tmp_path: Path,
    worker_session: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """実行中に中止しても、受付時の状態（ここでは ready）へ戻る。"""
    job = upload_job(db_session, dataset, tmp_path)
    job.params = {**job.params, "previous_status": "ready"}
    db_session.commit()
    monkeypatch.setattr(
        import_service, "run_import", Mock(side_effect=job_service.JobCancelledError())
    )

    assert tasks.import_gtfs_zip(job.id) == {"error": "canceled"}

    db_session.refresh(job)
    db_session.refresh(dataset)
    assert job.status == "canceled"
    assert dataset.status == "ready"


def test_canceled_import_without_recorded_status_falls_back_to_failed() -> None:
    """受付時の状態を持たない古い Job は、従来どおり import_failed にする。"""
    assert job_service.status_after_canceled_import(Job(params={})) == "import_failed"
    assert (
        job_service.status_after_canceled_import(Job(params={"previous_status": "importing"}))
        == "import_failed"
    )
    assert (
        job_service.status_after_canceled_import(Job(params={"previous_status": "created"}))
        == "created"
    )
