"""Dataset の作成・削除（API 設計 5-1 / 要件16）。

**取り込み済みの Dataset が削除できることを保証する。** 兄弟テーブル間の
`ON DELETE RESTRICT`（`stop_times.stop_pk → stops.pk`）は同じ文の中で即座に
検査されるため、`datasets` の CASCADE だけに任せると削除が失敗する。
配下を子から親の順に消してから Dataset を消す必要がある
（`repositories/gtfs_purge.py`）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, Project
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="Dataset API")
    db_session.add(item)
    db_session.commit()
    return item


@pytest.fixture
def admin(db_client: TestClient, db_session: Session, project: Project) -> TestClient:
    login_as(db_client, db_session, username="admin_datasets", role="admin")
    return db_client


def imported_dataset(
    session: Session, project: Project, tmp_path: Path, name: str = "feed"
) -> Dataset:
    """実データを入れた Dataset。**空の Dataset では今回の不具合を再現できない。**"""
    ds = Dataset(project_id=project.id, name=name, source_type="upload", status="ready")
    session.add(ds)
    session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            session,
            dataset_id=ds.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(session, ds, result)
    session.commit()
    return ds


def counts(session: Session, dataset_id: int) -> dict[str, int]:
    tables = ("stops", "routes", "trips", "shapes", "calendar", "agency")
    result: dict[str, int] = {}
    for table in tables:
        result[table] = (
            session.scalar(
                text(f"SELECT count(*) FROM {table} WHERE dataset_id = :ds"),  # noqa: S608
                {"ds": dataset_id},
            )
            or 0
        )
    result["stop_times"] = (
        session.scalar(
            text(
                "SELECT count(*) FROM stop_times WHERE trip_pk IN "
                "(SELECT pk FROM trips WHERE dataset_id = :ds)"
            ),
            {"ds": dataset_id},
        )
        or 0
    )
    result["shape_points"] = (
        session.scalar(
            text(
                "SELECT count(*) FROM shape_points WHERE shape_pk IN "
                "(SELECT pk FROM shapes WHERE dataset_id = :ds)"
            ),
            {"ds": dataset_id},
        )
        or 0
    )
    return result


# =============================================================================
# 作成
# =============================================================================
def test_create_dataset(admin: TestClient, project: Project) -> None:
    response = admin.post("/api/datasets", json={"project_id": project.id, "name": "2026春ダイヤ"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "2026春ダイヤ"
    # 取り込み前は created。ここから Import へ進む
    assert body["status"] == "created"
    assert body["version"] == 1


def test_create_dataset_with_revision_role(admin: TestClient, project: Project) -> None:
    response = admin.post(
        "/api/datasets",
        json={
            "project_id": project.id,
            "name": "2026春ダイヤ（改正後）",
            "revision_role": "post_revision",
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["revision_role"] == "post_revision"


def test_create_dataset_rejects_unknown_revision_role(admin: TestClient, project: Project) -> None:
    response = admin.post(
        "/api/datasets",
        json={"project_id": project.id, "name": "x", "revision_role": "no-such-role"},
    )

    assert response.status_code == 422


def test_update_dataset_revision_role(admin: TestClient, project: Project) -> None:
    created = admin.post("/api/datasets", json={"project_id": project.id, "name": "y"}).json()
    assert created["revision_role"] is None

    response = admin.patch(
        f"/api/datasets/{created['id']}",
        json={"version": created["version"], "revision_role": "current"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["revision_role"] == "current"

    # クリアは別フラグ（`revision_role: None` だけでは「変更しない」と区別できない）
    cleared = admin.patch(
        f"/api/datasets/{created['id']}",
        json={"version": response.json()["version"], "clear_revision_role": True},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["revision_role"] is None


def test_create_dataset_requires_existing_project(admin: TestClient) -> None:
    response = admin.post("/api/datasets", json={"project_id": 999_999, "name": "x"})

    assert response.status_code == 404


def test_update_spec_settings_fare_attributes_exempt(
    admin: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """複雑な運賃のみの申告は spec 設定で更新でき、再検証を促す。"""
    dataset = imported_dataset(db_session, project, tmp_path)
    assert dataset.fare_attributes_exempt is False

    response = admin.patch(
        f"/api/datasets/{dataset.id}/spec",
        json={"version": dataset.version, "fare_attributes_exempt": True},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dataset"]["fare_attributes_exempt"] is True
    assert body["revalidation_recommended"] is True


def test_editor_cannot_create_dataset(
    db_client: TestClient, db_session: Session, project: Project
) -> None:
    """器の作成は admin のみ（`manage_datasets`）。"""
    login_as(db_client, db_session, username="editor_datasets", role="editor")

    response = db_client.post("/api/datasets", json={"project_id": project.id, "name": "x"})

    assert response.status_code == 403


# =============================================================================
# 削除（要件16）
# =============================================================================
def test_delete_imported_dataset_removes_gtfs_rows(
    admin: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**取り込み済みの Dataset を削除できる。**

    兄弟テーブル間の RESTRICT のせいで `datasets` の CASCADE 任せでは
    500 になっていた。配下を子から親の順に消してから消す。
    """
    dataset = imported_dataset(db_session, project, tmp_path)
    before = counts(db_session, dataset.id)
    assert before["stop_times"] > 0
    assert before["shape_points"] > 0

    response = admin.delete(f"/api/datasets/{dataset.id}", params={"version": dataset.version})

    assert response.status_code == 204, response.text
    assert admin.get(f"/api/datasets/{dataset.id}").status_code == 404

    after = counts(db_session, dataset.id)
    # **配下の行が残らない。** 残ると次に同じ pk 空間を使う取り込みで壊れる
    assert all(value == 0 for value in after.values()), after


def test_delete_dataset_keeps_audit_log(
    admin: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """監査ログは Dataset を消しても残る（設計書 E-7 / 要件26）。"""
    dataset = imported_dataset(db_session, project, tmp_path)

    admin.delete(f"/api/datasets/{dataset.id}", params={"version": dataset.version})

    row = db_session.execute(
        text(
            "SELECT summary, entity_id, dataset_id FROM audit_logs "
            "WHERE entity_type = 'datasets' AND action = 'DELETE' "
            "ORDER BY id DESC LIMIT 1"
        )
    ).first()

    assert row is not None
    assert "削除" in row[0]
    assert row[1] == dataset.id
    # dataset_id は SET NULL される（参照先が消えても記録は残す）
    assert row[2] is None


def test_delete_dataset_requires_current_version(
    admin: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    dataset = imported_dataset(db_session, project, tmp_path)

    response = admin.delete(f"/api/datasets/{dataset.id}", params={"version": dataset.version + 5})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "VERSION_CONFLICT"
    # 拒否されたら何も消えていない
    assert counts(db_session, dataset.id)["stop_times"] > 0


def test_delete_dataset_while_importing_is_rejected(
    admin: TestClient, db_session: Session, project: Project
) -> None:
    """取り込み中は消せない。Worker が消えた行を書き続けるため。"""
    ds = Dataset(project_id=project.id, name="取り込み中", source_type="upload", status="importing")
    db_session.add(ds)
    db_session.commit()

    response = admin.delete(f"/api/datasets/{ds.id}", params={"version": ds.version})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATASET_BUSY"


def test_delete_dataset_keeps_other_datasets(
    admin: TestClient, db_session: Session, project: Project, tmp_path: Path
) -> None:
    """**同じ Project の別 Dataset を巻き込まない。**"""
    kept = imported_dataset(db_session, project, tmp_path / "a", name="残す")
    removed = imported_dataset(db_session, project, tmp_path / "b", name="消す")

    response = admin.delete(f"/api/datasets/{removed.id}", params={"version": removed.version})

    assert response.status_code == 204, response.text
    remaining = counts(db_session, kept.id)
    assert remaining["stops"] == 4
    assert remaining["stop_times"] == 6


@pytest.fixture
def deleted_files(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """原本 ZIP の削除要求を記録する（実ファイルは触らない）。"""
    recorded: list[str | None] = []

    class FakeStore:
        def delete(self, relative_path: str | None) -> bool:
            recorded.append(relative_path)
            return True

    from app.api.routers import datasets as datasets_router

    monkeypatch.setattr(datasets_router, "get_file_store", lambda: FakeStore())
    return recorded


@pytest.mark.parametrize(
    ("delete_original", "expected"),
    [(False, 0), (True, 1)],
)
def test_original_zip_is_kept_unless_asked(
    admin: TestClient,
    db_session: Session,
    project: Project,
    tmp_path: Path,
    deleted_files: list[str | None],
    delete_original: bool,
    expected: int,
) -> None:
    """**原本は既定で残す**（要件40）。消すのは明示したときだけ。"""
    dataset = imported_dataset(db_session, project, tmp_path)
    dataset.original_file_path = f"datasets/{dataset.id}/original.zip"
    db_session.commit()

    response = admin.delete(
        f"/api/datasets/{dataset.id}",
        params={"version": dataset.version, "delete_original": str(delete_original).lower()},
    )

    assert response.status_code == 204, response.text
    assert len(deleted_files) == expected
