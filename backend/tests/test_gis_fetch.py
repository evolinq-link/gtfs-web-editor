"""GIS分析レイヤの自動取得(Service層)の統合テスト。

不動産情報ライブラリへは出ない。`gis_import_service` が使う
`tiles_covering_bbox`/`httpx.get` を差し替えて検証する
(`tests/test_reinfolib.py`/`tests/test_feed_registry.py` と同じ型)。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ConflictError, ValidationError
from app.integrations.reinfolib.client import ReinfolibNotConfiguredError
from app.models.gis_layer import GisFeature, GisImportBatch
from app.models.user import User
from app.services import gis_import_service
from tests.conftest import requires_db
from tests.factories import make_user

pytestmark = requires_db


@pytest.fixture
def actor(db_session: Session) -> User:
    user = make_user(db_session, username="gis_fetch_actor", is_system_admin=True)
    db_session.commit()
    return user


@pytest.fixture(autouse=True)
def reinfolib_configured(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """既定でAPIキーを設定しておく(未設定ケースは個別のテストで上書きする)。"""
    monkeypatch.setenv("REINFOLIB_API_KEY", "test-key")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _two_tiles(monkeypatch: pytest.MonkeyPatch) -> None:
    """`tiles_covering_bbox` を2枚の固定タイルへ差し替える。

    実際の都道府県矩形は(小さい都道府県でも)200枚以上のタイルになるため、
    サービス層のロジック検証では現実のジオメトリから切り離す。
    """
    monkeypatch.setattr(
        gis_import_service, "tiles_covering_bbox", lambda bbox, zoom: [(1, 1), (1, 2)]
    )


def _stub_httpx_get(responses: list[dict[str, Any]]) -> Any:
    """タイルごとに順番に異なる応答を返す(2回呼ばれる想定)。"""
    calls = {"n": 0}

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        payload = responses[min(calls["n"], len(responses) - 1)]
        calls["n"] += 1
        return httpx.Response(
            200,
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            request=httpx.Request("GET", url),
        )

    return fake_get


def _batch_of(session: Session, job_params_batch_id: object) -> GisImportBatch:
    batch = session.get(GisImportBatch, job_params_batch_id)
    assert batch is not None
    return batch


# =============================================================================
# prepare_fetch: 入力検証
# =============================================================================
def test_prepare_fetch_rejects_layer_type_without_reinfolib_coverage(
    db_session: Session, actor: User
) -> None:
    with pytest.raises(ValidationError):
        gis_import_service.prepare_fetch(
            db_session,
            layer_type="elevation_slope_mesh",
            prefecture_code="13",
            year=None,
            actor=actor,
        )


def test_prepare_fetch_requires_year_for_land_price(db_session: Session, actor: User) -> None:
    with pytest.raises(ValidationError):
        gis_import_service.prepare_fetch(
            db_session,
            layer_type="land_price_public",
            prefecture_code="13",
            year=None,
            actor=actor,
        )


def test_prepare_fetch_requires_reinfolib_configured(
    db_session: Session, actor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REINFOLIB_API_KEY", "")
    get_settings.cache_clear()

    with pytest.raises(ReinfolibNotConfiguredError):
        gis_import_service.prepare_fetch(
            db_session, layer_type="school", prefecture_code="13", year=None, actor=actor
        )

    get_settings.cache_clear()


def test_prepare_fetch_blocks_concurrent_with_upload(
    db_session: Session, actor: User, tmp_path: Path
) -> None:
    """アップロードと自動取得は同じ排他制御を共有する。"""
    gis_import_service.prepare_import(
        db_session,
        layer_type="school",
        prefecture_code="13",
        temp_path=str(tmp_path / "a.zip"),
        filename="a.zip",
        actor=actor,
    )

    with pytest.raises(ConflictError):
        gis_import_service.prepare_fetch(
            db_session, layer_type="medical_facility", prefecture_code="14", year=None, actor=actor
        )


# =============================================================================
# run_fetch: 都道府県コードによる絞り込み(school は行政区域コードを持つ)
# =============================================================================
def test_run_fetch_school_filters_by_admin_code_prefix(
    db_session: Session, actor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_tiles(monkeypatch)
    monkeypatch.setattr(
        httpx,
        "get",
        _stub_httpx_get(
            [
                {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [139.7, 35.7]},
                            "properties": {"P29_001": 13101, "P29_004_ja": "対象校"},
                        },
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [135.5, 34.7]},
                            "properties": {"P29_001": 27100, "P29_004_ja": "対象外府県の学校"},
                        },
                    ],
                },
                {"type": "FeatureCollection", "features": []},
            ]
        ),
    )

    job = gis_import_service.prepare_fetch(
        db_session, layer_type="school", prefecture_code="13", year=None, actor=actor
    )
    batch = _batch_of(db_session, job.params["batch_id"])

    result = gis_import_service.run_fetch(db_session, job=job, batch=batch)

    assert result["row_count"] == 1
    assert result["out_of_prefecture_dropped"] == 1
    assert result["boundary_approximate"] is False

    features = db_session.scalars(
        select(GisFeature).where(GisFeature.import_batch_id == batch.id)
    ).all()
    assert len(features) == 1
    assert features[0].properties["P29_004_ja"] == "対象校"
    assert features[0].prefecture_code == "13"


def test_run_fetch_population_mesh_dedups_by_mesh_id(
    db_session: Session, actor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一メッシュがタイル境界の両側から重複して返ってきても1行にする。"""
    _two_tiles(monkeypatch)
    duplicate_feature = {
        "type": "Feature",
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [[139.0, 36.0], [139.1, 36.0], [139.1, 36.1], [139.0, 36.1], [139.0, 36.0]]
            ],
        },
        "properties": {"MESH_ID": "53393611", "SHICODE": 13101, "PTN_2020": 1234},
    }
    monkeypatch.setattr(
        httpx,
        "get",
        _stub_httpx_get(
            [
                {"type": "FeatureCollection", "features": [duplicate_feature]},
                {"type": "FeatureCollection", "features": [duplicate_feature]},
            ]
        ),
    )

    job = gis_import_service.prepare_fetch(
        db_session, layer_type="population_mesh", prefecture_code="13", year=None, actor=actor
    )
    batch = _batch_of(db_session, job.params["batch_id"])

    result = gis_import_service.run_fetch(db_session, job=job, batch=batch)

    assert result["row_count"] == 1
    assert result["duplicate_skipped"] == 1

    feature = db_session.scalar(select(GisFeature).where(GisFeature.import_batch_id == batch.id))
    assert feature is not None
    assert feature.mesh_code == "53393611"


def test_run_fetch_medical_facility_has_no_admin_filter(
    db_session: Session, actor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """行政区域コードを持たない種別は bbox のみで絞り込み、その旨を結果に残す。"""
    _two_tiles(monkeypatch)
    monkeypatch.setattr(
        httpx,
        "get",
        _stub_httpx_get(
            [
                {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [139.7, 35.7]},
                            "properties": {"P04_002_ja": "テスト病院", "P04_003_ja": "東京都..."},
                        }
                    ],
                },
                {"type": "FeatureCollection", "features": []},
            ]
        ),
    )

    job = gis_import_service.prepare_fetch(
        db_session, layer_type="medical_facility", prefecture_code="13", year=None, actor=actor
    )
    batch = _batch_of(db_session, job.params["batch_id"])

    result = gis_import_service.run_fetch(db_session, job=job, batch=batch)

    assert result["row_count"] == 1
    assert result["out_of_prefecture_dropped"] == 0
    assert result["boundary_approximate"] is True


def test_run_fetch_land_price_passes_year_and_price_classification(
    db_session: Session, actor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_tiles(monkeypatch)
    seen_params: list[dict[str, Any]] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        seen_params.append(kwargs.get("params", {}))
        return httpx.Response(
            200,
            content=json.dumps({"type": "FeatureCollection", "features": []}).encode(),
            headers={"Content-Type": "application/json"},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx, "get", fake_get)

    job = gis_import_service.prepare_fetch(
        db_session, layer_type="land_price_public", prefecture_code="13", year=2024, actor=actor
    )
    batch = _batch_of(db_session, job.params["batch_id"])

    gis_import_service.run_fetch(db_session, job=job, batch=batch)

    assert seen_params[0]["year"] == "2024"
    assert seen_params[0]["priceClassification"] == "0"


def test_run_fetch_geometry_mismatch_is_skipped_and_counted(
    db_session: Session, actor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ポイントを期待する種別にポリゴンが混ざっていたら、その行だけ落として数える。"""
    _two_tiles(monkeypatch)
    monkeypatch.setattr(
        httpx,
        "get",
        _stub_httpx_get(
            [
                {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {
                                "type": "Polygon",
                                "coordinates": [
                                    [[139.0, 36.0], [139.1, 36.0], [139.1, 36.1], [139.0, 36.0]]
                                ],
                            },
                            "properties": {"P29_001": 13101},
                        }
                    ],
                },
                {"type": "FeatureCollection", "features": []},
            ]
        ),
    )

    job = gis_import_service.prepare_fetch(
        db_session, layer_type="school", prefecture_code="13", year=None, actor=actor
    )
    batch = _batch_of(db_session, job.params["batch_id"])

    result = gis_import_service.run_fetch(db_session, job=job, batch=batch)

    assert result["row_count"] == 0
    assert result["skipped_geometry_mismatch"] == 1
