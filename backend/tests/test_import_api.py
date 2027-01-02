"""Import / Job / Validation API のテスト（API 設計 5-2 / 5-4 / 8章）。

**API の責務は「受け付けるか、拒否するか」までである。** 取り込み本体は
Worker が行うため、ここでは Job が正しく積まれることと、危険な入力が
同期的に拒否されることを検証する。取り込み結果そのものは
`test_import.py` が Service 層で検証する。
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Dataset, Job
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import zip_bytes

pytestmark = requires_db


@pytest.fixture(autouse=True)
def no_celery(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Celery へ積む部分を差し替える。

    ここでブローカへ繋ぐと、テストが Redis の有無に左右される。積まれた
    job_id を記録しておき、「積まれたこと」だけを検証する。
    """
    enqueued: list[int] = []

    from app.services import job_service

    def fake_enqueue_job(session: Any, job: Job, task: Any, **_: Any) -> None:
        enqueued.append(job.id)

    monkeypatch.setattr(job_service, "enqueue_job", fake_enqueue_job)
    return enqueued


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    project = make_project(db_session, name="取り込み API")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="feed", source_type="upload", status="created")
    db_session.add(ds)
    db_session.commit()
    return ds


def as_editor(client: TestClient, session: Session) -> None:
    login_as(client, session, username="editor1", role="editor")


def upload(client: TestClient, dataset_id: int, content: bytes, **data: Any) -> Any:
    return client.post(
        f"/api/datasets/{dataset_id}/import/upload",
        files={"file": ("feed.zip", content, "application/zip")},
        data=data,
    )


# =============================================================================
# アップロード
# =============================================================================
def test_upload_accepts_zip_and_returns_202(
    db_client: TestClient, db_session: Session, dataset: Dataset, no_celery: list[int]
) -> None:
    as_editor(db_client, db_session)

    response = upload(db_client, dataset.id, zip_bytes("mini_feed_jp4"))

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["type"] == "IMPORT_ZIP"
    assert body["status"] == "queued"
    assert no_celery == [body["job_id"]]

    job = db_session.get(Job, body["job_id"])
    assert job is not None
    assert job.dataset_id == dataset.id
    assert job.params["filename"] == "feed.zip"
    # Worker が読む一時ファイルが実在すること
    assert Path(job.params["temp_path"]).is_file()
    Path(job.params["temp_path"]).unlink(missing_ok=True)


def test_upload_marks_dataset_importing(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """受付時点で `importing` にする。二重受付を防ぐ根拠になる（設計書 E-3）。"""
    as_editor(db_client, db_session)

    upload(db_client, dataset.id, zip_bytes("mini_feed_jp4"))

    db_session.expire(dataset)
    assert dataset.status == "importing"


def test_second_upload_while_importing_returns_409(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    as_editor(db_client, db_session)
    upload(db_client, dataset.id, zip_bytes("mini_feed_jp4"))

    response = upload(db_client, dataset.id, zip_bytes("mini_feed_jp4"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] in ("DATASET_BUSY", "JOB_ALREADY_RUNNING")


def test_non_zip_upload_returns_415(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**Content-Type を信用しない。** 先頭バイトで判定する（設計書 I-3）。"""
    as_editor(db_client, db_session)

    response = upload(db_client, dataset.id, b"I am not a zip, but I claim to be one")

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"
    db_session.expire(dataset)
    assert dataset.status == "created"


def test_empty_upload_returns_415(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    as_editor(db_client, db_session)

    response = upload(db_client, dataset.id, b"")

    assert response.status_code == 415


def test_oversized_upload_returns_413(
    db_client: TestClient, db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上限は**受信しながら実測で**監視する（設計書 I-3）。"""
    monkeypatch.setenv("GTFS_MAX_UPLOAD_SIZE", "512")
    get_settings.cache_clear()
    as_editor(db_client, db_session)

    response = upload(db_client, dataset.id, zip_bytes("mini_feed_jp4"))

    assert response.status_code == 413
    body = response.json()
    assert body["error"]["code"] == "UPLOAD_TOO_LARGE"
    assert body["error"]["details"]["limit_bytes"] == 512


def test_upload_does_not_leave_temp_file_on_rejection(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """拒否した入力の一時ファイルを残さない。溜まると容量を食う。"""
    from app.integrations.storage import get_file_store

    temp_dir = get_file_store().temp_path("probe.zip").parent
    before = set(temp_dir.glob("upload-*.zip"))

    as_editor(db_client, db_session)
    upload(db_client, dataset.id, b"not a zip")

    assert set(temp_dir.glob("upload-*.zip")) == before


def test_upload_rejected_by_import_guard_leaves_no_temp_zip(
    db_client: TestClient, db_session: Session, dataset: Dataset, no_celery: list[int]
) -> None:
    from app.integrations.storage import get_file_store

    dataset.status = "importing"
    db_session.commit()
    temp_dir = get_file_store().temp_path("probe.zip").parent
    before = set(temp_dir.glob("upload-*.zip"))

    as_editor(db_client, db_session)
    response = upload(db_client, dataset.id, zip_bytes("mini_feed_jp4"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATASET_BUSY"
    assert set(temp_dir.glob("upload-*.zip")) == before
    assert no_celery == []


def test_viewer_cannot_upload(db_client: TestClient, db_session: Session, dataset: Dataset) -> None:
    login_as(db_client, db_session, username="viewer1", role="viewer")

    response = upload(db_client, dataset.id, zip_bytes("mini_feed_jp4"))

    assert response.status_code == 403
    assert response.json()["error"]["details"]["required_permission"] == "import"


def test_upload_to_missing_dataset_returns_404(db_client: TestClient, db_session: Session) -> None:
    as_editor(db_client, db_session)

    response = upload(db_client, 99_999_999, zip_bytes("mini_feed_jp4"))

    assert response.status_code == 404


# =============================================================================
# URL 取り込み（SSRF 検証は同期的に行う）
# =============================================================================
@pytest.fixture
def resolve_public(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(*args: object, **kwargs: object) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)


def test_url_import_is_accepted(
    db_client: TestClient,
    db_session: Session,
    dataset: Dataset,
    resolve_public: None,
    no_celery: list[int],
) -> None:
    as_editor(db_client, db_session)

    response = db_client.post(
        f"/api/datasets/{dataset.id}/import/url",
        json={"url": "https://gtfs.example.jp/feed.zip"},
    )

    assert response.status_code == 202, response.text
    assert response.json()["type"] == "IMPORT_URL"
    db_session.expire(dataset)
    assert dataset.source_url == "https://gtfs.example.jp/feed.zip"
    assert dataset.source_type == "url"


def test_url_import_rejects_internal_address_synchronously(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**Job を作る前に拒否する。**

    「受け付けたが後で失敗する」体験を避けるため（API 設計 5-2）。
    """
    as_editor(db_client, db_session)

    response = db_client.post(
        f"/api/datasets/{dataset.id}/import/url",
        json={"url": "http://localhost:8000/feed.zip"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "URL_NOT_ALLOWED"
    db_session.expire(dataset)
    assert dataset.status == "created"
    assert db_session.query(Job).filter(Job.dataset_id == dataset.id).count() == 0


def test_url_import_rejects_file_scheme(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    as_editor(db_client, db_session)

    response = db_client.post(
        f"/api/datasets/{dataset.id}/import/url",
        json={"url": "file:///etc/passwd"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["reason"] == "scheme_not_allowed"


# =============================================================================
# Job
# =============================================================================
def test_job_status_can_be_polled(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    as_editor(db_client, db_session)
    job_id = upload(db_client, dataset.id, zip_bytes("mini_feed_jp4")).json()["job_id"]

    response = db_client.get(f"/api/jobs/{job_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == job_id
    assert body["status"] == "queued"
    assert body["progress"] == 0
    # ポーリング間隔をサーバが指示する（UI 設計 5章）
    assert "Retry-After" in response.headers


def test_job_list_can_filter_by_dataset(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    as_editor(db_client, db_session)
    upload(db_client, dataset.id, zip_bytes("mini_feed_jp4"))

    response = db_client.get("/api/jobs", params={"dataset_id": dataset.id})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["dataset_id"] == dataset.id


def test_missing_job_returns_404(db_client: TestClient, db_session: Session) -> None:
    as_editor(db_client, db_session)

    assert db_client.get("/api/jobs/99999999").status_code == 404


# =============================================================================
# Validation API
# =============================================================================
def test_latest_validation_is_404_before_any_run(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    as_editor(db_client, db_session)

    response = db_client.get(f"/api/datasets/{dataset.id}/validation/latest")

    assert response.status_code == 404


def test_validation_rules_are_listed_for_the_dataset_profile(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """適用されるルールを一覧できる（要件12 / UI 設計 11章）。

    「どのルールで検証されているのか」が見えないと、指摘の意味が判断できない。
    """
    dataset.validation_profile = "gtfs_jp_4"
    db_session.commit()
    as_editor(db_client, db_session)

    response = db_client.get(f"/api/datasets/{dataset.id}/validation/rules")

    assert response.status_code == 200
    rules = response.json()
    codes = {rule["code"] for rule in rules}
    # JP 固有ルールが含まれること（設計書 A-5-5）
    assert "JP_MISSING_STOP_NAME_READING" in codes


def test_validation_run_accepts_selected_profile(
    db_client: TestClient,
    db_session: Session,
    dataset: Dataset,
    no_celery: list[int],
) -> None:
    """品質チェックで選んだ GTFS 規格を Job に渡す。

    検査だけの指定であり、Dataset の validation_profile（出力・通常検証の設定）
    は変えない。
    """
    dataset.validation_profile = "gtfs_jp_4"
    db_session.commit()
    as_editor(db_client, db_session)

    response = db_client.post(
        f"/api/datasets/{dataset.id}/validation/runs",
        json={"profile": "gtfs_jp_3"},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["type"] == "VALIDATE"
    job = db_session.get(Job, body["job_id"])
    assert job is not None
    assert job.params["profile"] == "gtfs_jp_3"
    assert no_celery == [job.id]

    db_session.refresh(dataset)
    assert dataset.validation_profile == "gtfs_jp_4"

    invalid = db_client.post(
        f"/api/datasets/{dataset.id}/validation/runs",
        json={"profile": "gtfs_unknown"},
    )
    assert invalid.status_code == 422


def test_validation_rules_exclude_jp_rules_for_international_profile(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**国際標準プロファイルでは JP 固有ルールを出さない。**

    ここが崩れると、国際標準のフィードが JP 固有 ERROR で埋もれる。
    """
    dataset.validation_profile = "international"
    db_session.commit()
    as_editor(db_client, db_session)

    response = db_client.get(f"/api/datasets/{dataset.id}/validation/rules")

    assert response.status_code == 200
    codes = {rule["code"] for rule in response.json()}
    assert codes
    assert not any(code.startswith("JP_") for code in codes)
