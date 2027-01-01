"""GIS分析レイヤの取り込み(Service層)の統合テスト。

実データ(学校・医療機関等の配布ファイル)は用意できないため、
`tests/gis_helpers.py` が geopandas 自身で書き出した小さな Shapefile を
ZIP 化したものを使う。ZIP の安全性検証(`SafeZipArchive`)そのものは
`test_archive.py` が別途担うため、ここでは GIS 取り込み固有の検証
(座標系・幾何タイプ・属性の JSONB 化・batch 単位の削除)に絞る。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ValidationError
from app.models.gis_layer import GisFeature, GisImportBatch
from app.models.user import User
from app.services import gis_import_service
from tests.conftest import requires_db
from tests.factories import make_user
from tests.gis_helpers import shapefile_zip_bytes

pytestmark = requires_db


@pytest.fixture
def actor(db_session: Session) -> User:
    user = make_user(db_session, username="gis_import_actor", is_system_admin=True)
    db_session.commit()
    return user


def _write_zip(tmp_path: Path, name: str, content: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


# =============================================================================
# 入力検証
# =============================================================================
def test_validate_layer_type_rejects_unknown_value() -> None:
    with pytest.raises(ValidationError):
        gis_import_service.validate_layer_type("not_a_layer")


def test_validate_prefecture_code_rejects_out_of_range() -> None:
    with pytest.raises(ValidationError):
        gis_import_service.validate_prefecture_code("48")
    with pytest.raises(ValidationError):
        gis_import_service.validate_prefecture_code("1")


def test_prepare_import_rejects_unknown_layer_type(
    db_session: Session, actor: User, tmp_path: Path
) -> None:
    with pytest.raises(ValidationError):
        gis_import_service.prepare_import(
            db_session,
            layer_type="not_a_layer",
            prefecture_code="13",
            temp_path=str(tmp_path / "x.zip"),
            filename="x.zip",
            actor=actor,
        )


# =============================================================================
# 取り込み本体
# =============================================================================
def test_run_import_point_layer_creates_features(
    db_session: Session, actor: User, tmp_path: Path
) -> None:
    content = shapefile_zip_bytes(
        geometry_kind="point",
        properties=[
            {"name": "第一小学校", "capacity": 300},
            {"name": "第二小学校", "capacity": 450},
        ],
    )
    zip_path = _write_zip(tmp_path, "school.zip", content)

    job = gis_import_service.prepare_import(
        db_session,
        layer_type="school",
        prefecture_code="13",
        temp_path=str(zip_path),
        filename="school.zip",
        actor=actor,
    )
    batch = db_session.get(GisImportBatch, job.params["batch_id"])
    assert batch is not None

    result = gis_import_service.run_import(db_session, job=job, batch=batch, zip_path=zip_path)

    assert result["row_count"] == 2
    assert batch.status == "completed"
    assert batch.row_count == 2
    # Progress is committed by a separate connection for running Worker jobs.
    # This service-only fixture has not dispatched/committed its queued Job.
    assert job.status == "queued"

    features = db_session.scalars(
        select(GisFeature).where(GisFeature.import_batch_id == batch.id).order_by(GisFeature.id)
    ).all()
    assert len(features) == 2
    assert {f.properties["name"] for f in features} == {"第一小学校", "第二小学校"}
    assert all(f.layer_type == "school" for f in features)
    assert all(f.prefecture_code == "13" for f in features)


def test_run_import_polygon_layer_creates_features(
    db_session: Session, actor: User, tmp_path: Path
) -> None:
    content = shapefile_zip_bytes(geometry_kind="polygon")
    zip_path = _write_zip(tmp_path, "mesh.zip", content)

    job = gis_import_service.prepare_import(
        db_session,
        layer_type="population_mesh",
        prefecture_code="01",
        temp_path=str(zip_path),
        filename="mesh.zip",
        actor=actor,
    )
    batch = db_session.get(GisImportBatch, job.params["batch_id"])
    assert batch is not None

    result = gis_import_service.run_import(db_session, job=job, batch=batch, zip_path=zip_path)
    assert result["row_count"] == 2
    assert batch.status == "completed"


def test_run_import_rejects_geometry_kind_mismatch(
    db_session: Session, actor: User, tmp_path: Path
) -> None:
    """点データを面データ用の種別(population_mesh)に投げ込むと拒否される。"""
    content = shapefile_zip_bytes(geometry_kind="point")
    zip_path = _write_zip(tmp_path, "mismatch.zip", content)

    job = gis_import_service.prepare_import(
        db_session,
        layer_type="population_mesh",
        prefecture_code="13",
        temp_path=str(zip_path),
        filename="mismatch.zip",
        actor=actor,
    )
    batch = db_session.get(GisImportBatch, job.params["batch_id"])
    assert batch is not None

    with pytest.raises(ValidationError):
        gis_import_service.run_import(db_session, job=job, batch=batch, zip_path=zip_path)


def test_run_import_rejects_missing_prj(db_session: Session, actor: User, tmp_path: Path) -> None:
    """.prj が無い(座標系不明)場合は明示的に拒否する。"""
    content = shapefile_zip_bytes(geometry_kind="point", include_prj=False)
    zip_path = _write_zip(tmp_path, "no_prj.zip", content)

    job = gis_import_service.prepare_import(
        db_session,
        layer_type="school",
        prefecture_code="13",
        temp_path=str(zip_path),
        filename="no_prj.zip",
        actor=actor,
    )
    batch = db_session.get(GisImportBatch, job.params["batch_id"])
    assert batch is not None

    with pytest.raises(ValidationError):
        gis_import_service.run_import(db_session, job=job, batch=batch, zip_path=zip_path)


def test_fail_import_records_job_and_batch(
    db_session: Session, actor: User, tmp_path: Path
) -> None:
    content = shapefile_zip_bytes(geometry_kind="point")
    zip_path = _write_zip(tmp_path, "fail.zip", content)

    job = gis_import_service.prepare_import(
        db_session,
        layer_type="population_mesh",
        prefecture_code="13",
        temp_path=str(zip_path),
        filename="fail.zip",
        actor=actor,
    )
    batch = db_session.get(GisImportBatch, job.params["batch_id"])
    assert batch is not None

    try:
        gis_import_service.run_import(db_session, job=job, batch=batch, zip_path=zip_path)
    except Exception as exc:  # タスク層と同じ記録経路を検証する
        gis_import_service.fail_import(db_session, job=job, batch=batch, error=exc)

    assert job.status == "failed"
    assert job.error_code == "VALIDATION_ERROR"
    assert batch.status == "failed"
    assert batch.error_message is not None


# =============================================================================
# batch 単位の削除
# =============================================================================
def test_delete_batch_removes_features(db_session: Session, actor: User, tmp_path: Path) -> None:
    content = shapefile_zip_bytes(geometry_kind="point")
    zip_path = _write_zip(tmp_path, "delete.zip", content)

    job = gis_import_service.prepare_import(
        db_session,
        layer_type="school",
        prefecture_code="13",
        temp_path=str(zip_path),
        filename="delete.zip",
        actor=actor,
    )
    batch = db_session.get(GisImportBatch, job.params["batch_id"])
    assert batch is not None
    gis_import_service.run_import(db_session, job=job, batch=batch, zip_path=zip_path)
    batch_id = batch.id

    gis_import_service.delete_batch(db_session, batch_id, actor=actor)

    assert db_session.get(GisImportBatch, batch_id) is None
    remaining = db_session.scalars(
        select(GisFeature).where(GisFeature.import_batch_id == batch_id)
    ).all()
    assert remaining == []


def test_delete_batch_marks_stuck_job_as_failed(
    db_session: Session, actor: User, tmp_path: Path
) -> None:
    """batch を削除したら、まだ queued の Job も一緒に失敗扱いにする。

    そうしないと Job だけが孤立して残り、`ensure_no_running` が永久に
    次の取り込みをブロックし続ける(実際に本番で起きた事故の再発防止)。
    """
    job = gis_import_service.prepare_import(
        db_session,
        layer_type="school",
        prefecture_code="13",
        temp_path=str(tmp_path / "stuck.zip"),
        filename="stuck.zip",
        actor=actor,
    )
    batch_id = job.params["batch_id"]
    assert job.status == "queued"

    gis_import_service.delete_batch(db_session, batch_id, actor=actor)

    db_session.refresh(job)
    assert job.status == "failed"
    assert job.error_code == "NOT_FOUND"

    # 解除されたので、新しい取り込みを積めるようになっているはず
    new_job = gis_import_service.prepare_import(
        db_session,
        layer_type="medical_facility",
        prefecture_code="14",
        temp_path=str(tmp_path / "next.zip"),
        filename="next.zip",
        actor=actor,
    )
    assert new_job.id != job.id


def test_ensure_no_running_blocks_concurrent_import(
    db_session: Session, actor: User, tmp_path: Path
) -> None:
    gis_import_service.prepare_import(
        db_session,
        layer_type="school",
        prefecture_code="13",
        temp_path=str(tmp_path / "a.zip"),
        filename="a.zip",
        actor=actor,
    )

    from app.errors import ConflictError

    with pytest.raises(ConflictError):
        gis_import_service.prepare_import(
            db_session,
            layer_type="medical_facility",
            prefecture_code="14",
            temp_path=str(tmp_path / "b.zip"),
            filename="b.zip",
            actor=actor,
        )
