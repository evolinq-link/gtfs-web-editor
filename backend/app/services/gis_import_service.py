"""GIS分析レイヤの取り込み(Shapefile アップロード / 不動産情報ライブラリ自動取得 → gis_features)。

GTFS ZIP の取り込み（`import_service.py`）と違い、geopandas/pyogrio が
`.shp`/`.dbf`/`.shx`/`.prj` をファイルパスとして要求するため、実際に
一時ディレクトリへ展開する必要がある。**安全性検証は `SafeZipArchive` を
そのまま使う**（パストラバーサル・ZIP Bomb 対策を重複実装しない）。
検証済みの内容だけを一時ディレクトリへ書き出し、処理後は必ず削除する。

同期部分（`prepare_import`/`prepare_fetch`）が Job と `GisImportBatch` を作り、
非同期部分（`run_import`/`run_fetch`）が Worker から呼ばれて実際に取り込む
（`app/jobs/tasks.py` の型に合わせる）。
"""

from __future__ import annotations

import math
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from shapely.geometry import shape as shapely_shape
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError, NotFoundError, ValidationError
from app.gtfs.errors import ArchiveUnsafeError, UnsupportedMediaTypeError
from app.integrations.archive import SafeZipArchive
from app.integrations.reinfolib import (
    PREFECTURE_BBOX,
    REINFOLIB_DATASET_SPECS,
    ReinfolibNotConfiguredError,
    admin_code_prefecture,
    get_reinfolib_client,
    tiles_covering_bbox,
)
from app.logging import get_logger
from app.models.gis_layer import (
    GIS_LAYER_GEOMETRY_KIND,
    GIS_LAYER_TYPES,
    GisFeature,
    GisImportBatch,
)
from app.models.operations import Job
from app.models.user import User
from app.repositories.pagination import Page, paginate
from app.services import audit_service, job_service

logger = get_logger(__name__)

# タイル間の重複排除に使える一意キー(実 API で確認できている項目のみ)。
# 確証の無い種別(school/medical_facility/land_price_*)では重複排除を
# 行わない — 誤って別の施設・地点を同一とみなすリスクの方が大きいため
# （実装計画「不動産情報ライブラリからのGISレイヤ自動取得」参照）。
_REINFOLIB_DEDUP_PROPERTY: dict[str, str] = {
    "station_ridership": "S12_001c",
    "population_mesh": "MESH_ID",
}

# JIS X0401（都道府県コード、01〜47）
PREFECTURE_CODES = tuple(f"{i:02d}" for i in range(1, 48))

# .prj が無いと座標系が不明になる。原点不明の Shapefile を誤って取り込まない
# ため、他の構成要素と同様に必須とする。
REQUIRED_SHAPEFILE_EXTENSIONS = (".shp", ".shx", ".dbf", ".prj")

_GEOMETRY_KIND_BY_SHAPELY_TYPE = {
    "Point": "point",
    "MultiPoint": "point",
    "Polygon": "polygon",
    "MultiPolygon": "polygon",
}

# 1 回の INSERT に含める行数（大きすぎるとメモリを使い、小さすぎると遅い）
BATCH_INSERT_SIZE = 2_000


def validate_layer_type(layer_type: str) -> None:
    if layer_type not in GIS_LAYER_TYPES:
        raise ValidationError(
            "対象データの種別が不正です。", details={"field": "layer_type", "value": layer_type}
        )


def validate_prefecture_code(prefecture_code: str) -> None:
    if prefecture_code not in PREFECTURE_CODES:
        raise ValidationError(
            "都道府県コードが不正です(01〜47の2桁で指定してください)。",
            details={"field": "prefecture_code", "value": prefecture_code},
        )


def _record_import(session: Session, batch: GisImportBatch, *, actor: User) -> None:
    """全国共通の参照データで Project に属さないため `project_id` は無い。"""
    audit_service.record(
        session,
        action="IMPORT",
        actor=actor,
        entity_type="gis_import_batches",
        entity_id=batch.id,
        summary=(
            f"GIS分析レイヤ {batch.layer_type}（都道府県 {batch.prefecture_code}）の取り込みを開始"
        ),
        after=_batch_snapshot(batch),
    )


def _batch_snapshot(batch: GisImportBatch) -> dict[str, Any]:
    return {
        "layer_type": batch.layer_type,
        "prefecture_code": batch.prefecture_code,
        "source_filename": batch.source_filename,
        "status": batch.status,
    }


def prepare_import(
    session: Session,
    *,
    layer_type: str,
    prefecture_code: str,
    temp_path: str,
    filename: str,
    actor: User,
) -> Job:
    """同期部分。Job と `GisImportBatch` を作って返す(API は 202 を返す)。"""
    validate_layer_type(layer_type)
    validate_prefecture_code(prefecture_code)

    # 全国共通の参照データであり Project に属さないため、Dataset 単位ではなく
    # 種別を問わずグローバルに 1 件までとする(頻度の低い管理者操作であり、
    # 同時に複数の取り込みを許す必要が薄い)。
    job_service.ensure_no_running(session, job_types=("IMPORT_GIS_LAYER",))

    batch = GisImportBatch(
        layer_type=layer_type,
        prefecture_code=prefecture_code,
        source_filename=filename,
        status="processing",
        created_by=actor.id,
    )
    session.add(batch)
    session.flush()

    job = job_service.create(
        session,
        job_type="IMPORT_GIS_LAYER",
        params={
            "batch_id": batch.id,
            "layer_type": layer_type,
            "prefecture_code": prefecture_code,
            "source": "upload",
            "temp_path": temp_path,
            "filename": filename,
        },
        actor=actor,
    )
    _record_import(session, batch, actor=actor)
    return job


def prepare_fetch(
    session: Session,
    *,
    layer_type: str,
    prefecture_code: str,
    year: int | None,
    actor: User,
) -> Job:
    """同期部分(不動産情報ライブラリからの自動取得)。Job と `GisImportBatch` を作る。

    アップロード経由(`prepare_import`)と同じ `ensure_no_running` を使う
    （全国共通データの取り込みは、経路を問わず同時に1件までという既存の
    制約をそのまま継続する）。
    """
    validate_layer_type(layer_type)
    validate_prefecture_code(prefecture_code)

    spec = REINFOLIB_DATASET_SPECS.get(layer_type)
    if spec is None:
        raise ValidationError(
            "この種別は自動取得に対応していません。Shapefile(.zip)のアップロードをご利用ください。",
            details={"field": "layer_type", "value": layer_type},
        )
    if not get_settings().reinfolib_configured:
        raise ReinfolibNotConfiguredError()
    if spec.requires_year and year is None:
        raise ValidationError("この種別は年度の指定が必要です。", details={"field": "year"})

    job_service.ensure_no_running(session, job_types=("IMPORT_GIS_LAYER",))

    label = f"{spec.dataset_code} z{spec.zoom}" + (f" {year}年" if year is not None else "")
    batch = GisImportBatch(
        layer_type=layer_type,
        prefecture_code=prefecture_code,
        source="api",
        source_filename=label,
        status="processing",
        created_by=actor.id,
    )
    session.add(batch)
    session.flush()

    job = job_service.create(
        session,
        job_type="IMPORT_GIS_LAYER",
        params={
            "batch_id": batch.id,
            "layer_type": layer_type,
            "prefecture_code": prefecture_code,
            "source": "api",
            "year": year,
        },
        actor=actor,
    )
    _record_import(session, batch, actor=actor)
    return job


def _json_safe(value: Any) -> Any:
    """Shapefile の属性値(numpy/pandas 由来)を JSONB へ入れられる形にする。"""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bytes):
        # バイナリ属性は用途が無く、JSON にも入らない
        return None
    if hasattr(value, "item"):
        # numpy のスカラ型(int64/float64/bool_ 等)を Python 組み込み型へ
        return _json_safe(value.item())
    return value


def _find_shapefile(directory: Path) -> Path:
    shp_files = sorted(directory.rglob("*.shp"))
    if not shp_files:
        raise UnsupportedMediaTypeError(
            "ZIP 内に .shp ファイルが見つかりません。"
            "Shapefile 一式(.shp/.shx/.dbf/.prj)を含む ZIP をアップロードしてください。"
        )
    if len(shp_files) > 1:
        raise ArchiveUnsafeError(
            "multiple_shapefiles",
            "ZIP 内に .shp ファイルが複数含まれています。1 つだけにしてください。",
        )
    return shp_files[0]


def _validate_required_components(directory: Path, shp_path: Path) -> None:
    stem = shp_path.stem.lower()
    existing = {p.name.lower() for p in directory.iterdir()}
    missing = [ext for ext in REQUIRED_SHAPEFILE_EXTENSIONS if f"{stem}{ext}" not in existing]
    if missing:
        raise ValidationError(
            f"Shapefile 一式が揃っていません(不足: {', '.join(missing)})。"
            "座標系(.prj)を含む一式をまとめて ZIP 化してください。",
            details={"missing": missing},
        )


def _extract_safely(zip_path: Path, destination: Path) -> Path:
    """`SafeZipArchive` の検証を通しつつ、実ファイルとして展開する。

    geopandas/pyogrio は `.shp`/`.dbf`/`.shx`/`.prj` をファイルパスとして
    要求するため、GTFS の取り込みと違い実際にディスクへ書き出す必要がある。
    `SafeZipArchive.entry_names()` はディレクトリ部分を除いた basename のみを
    返す(パストラバーサル検証済み)ため、そのまま結合してよい。
    """
    with SafeZipArchive(zip_path) as archive:
        for name in archive.entry_names():
            (destination / name).write_bytes(archive.read(name))

    return _find_shapefile(destination)


def run_import(
    session: Session, *, job: Job, batch: GisImportBatch, zip_path: Path
) -> dict[str, Any]:
    """非同期部分。Worker から呼ばれる。

    `geopandas`(pandas/numpy/GDALを内包し、単体で約70MBのメモリを占める)は
    ここでだけ使うため、モジュール先頭ではなくこの関数の中で import する。
    そうしないと、この機能(Basicプラン限定・管理者専用のGIS取り込み)を
    一度も使わないプロセスでも、起動するたびに無条件でそのメモリを払う
    ことになる（uvicornは`--workers`ごとに`spawn`で別プロセスを立てるため、
    ワーカー数倍で効いてくる）。
    """
    import geopandas as gpd

    def progress(step: str, percent: int) -> None:
        job_service.checkpoint(session, job.id)
        job_service.report_progress(
            job.id, step=step, percent=percent, execution_token=job.execution_token
        )

    progress("ZIP を検証中", 5)

    with tempfile.TemporaryDirectory(prefix="gis-import-") as tmp:
        directory = Path(tmp)
        shp_path = _extract_safely(zip_path, directory)
        _validate_required_components(directory, shp_path)

        progress("Shapefile を読み込み中", 20)
        gdf = gpd.read_file(shp_path)

        if gdf.crs is None:
            raise ValidationError(
                "座標系(.prj)が不明な Shapefile です。座標系が判断できないため取り込めません。"
            )
        if gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs(epsg=4326)

        expected_kind = GIS_LAYER_GEOMETRY_KIND[batch.layer_type]
        actual_kinds = {
            _GEOMETRY_KIND_BY_SHAPELY_TYPE.get(geom_type)
            for geom_type in gdf.geometry.geom_type.dropna().unique()
        }
        if actual_kinds != {expected_kind}:
            kind_label = "ポイント" if expected_kind == "point" else "ポリゴン"
            raise ValidationError(
                f"この種別には{kind_label}のジオメトリが必要です。"
                f"アップロードされたファイルのジオメトリ: "
                f"{', '.join(sorted(k for k in actual_kinds if k)) or '不明'}",
                details={"expected": expected_kind, "actual": sorted(actual_kinds)},
            )

        progress("取り込み中", 40)

        geometry_column = gdf.geometry.name
        property_columns = [c for c in gdf.columns if c != geometry_column]
        records = gdf[property_columns].to_dict("records") if property_columns else [{}] * len(gdf)
        geometries = gdf.geometry.tolist()

        total = len(gdf)
        rows: list[dict[str, Any]] = []
        inserted = 0
        skipped = 0

        def flush_rows() -> None:
            nonlocal inserted, rows
            if not rows:
                return
            session.execute(insert(GisFeature), rows)
            inserted += len(rows)
            rows = []

        for props, geom in zip(records, geometries, strict=True):
            if geom is None or geom.is_empty:
                skipped += 1
                continue

            rows.append(
                {
                    "layer_type": batch.layer_type,
                    "prefecture_code": batch.prefecture_code,
                    "mesh_code": None,
                    "geom": f"SRID=4326;{geom.wkt}",
                    "properties": {key: _json_safe(value) for key, value in props.items()},
                    "import_batch_id": batch.id,
                }
            )

            if len(rows) >= BATCH_INSERT_SIZE:
                flush_rows()
                job_service.checkpoint(session, job.id, final=True)
                session.commit()
                progress("取り込み中", 40 + int(50 * (inserted + skipped) / max(total, 1)))

        flush_rows()

        if skipped:
            logger.warning(
                "gis import: skipped rows with empty geometry",
                extra={"extra_fields": {"batch_id": batch.id, "skipped": skipped}},
            )

        batch.status = "completed"
        batch.row_count = inserted
        session.flush()

    progress("完了", 100)
    return {"batch_id": batch.id, "row_count": inserted, "skipped": skipped}


def run_fetch(session: Session, *, job: Job, batch: GisImportBatch) -> dict[str, Any]:
    """非同期部分(不動産情報ライブラリからの自動取得)。Worker から呼ばれる。

    都道府県コードではなく XYZ タイル座標で問い合わせる API のため、対象の
    近似矩形(`PREFECTURE_BBOX`)を覆うタイルを列挙し、1 枚ずつ取得する
    （`app/integrations/reinfolib/` 参照）。
    """

    def progress(step: str, percent: int) -> None:
        job_service.checkpoint(session, job.id)
        job_service.report_progress(
            job.id, step=step, percent=percent, execution_token=job.execution_token
        )

    spec = REINFOLIB_DATASET_SPECS[batch.layer_type]
    bbox = PREFECTURE_BBOX[batch.prefecture_code]
    tiles = tiles_covering_bbox(bbox, spec.zoom)
    total_tiles = len(tiles)

    client = get_reinfolib_client()
    year = job.params.get("year")
    extra_params = dict(spec.extra_params)
    if year is not None:
        extra_params["year"] = str(year)

    expected_kind = GIS_LAYER_GEOMETRY_KIND[batch.layer_type]
    dedup_property = _REINFOLIB_DEDUP_PROPERTY.get(batch.layer_type)
    seen_keys: set[str] = set()

    rows: list[dict[str, Any]] = []
    inserted = 0
    skipped_geometry_mismatch = 0
    out_of_prefecture_dropped = 0
    duplicate_skipped = 0

    def flush_rows() -> None:
        nonlocal inserted, rows
        if not rows:
            return
        session.execute(insert(GisFeature), rows)
        inserted += len(rows)
        rows = []

    progress(f"タイル取得中(0/{total_tiles})", 1)

    for index, (x, y) in enumerate(tiles, start=1):
        job_service.checkpoint(session, job.id)
        collection = client.fetch_tile(
            spec.dataset_code, z=spec.zoom, x=x, y=y, extra_params=extra_params
        )

        for feature in collection.get("features", []):
            geometry = feature.get("geometry")
            properties = feature.get("properties") or {}
            if not isinstance(geometry, dict) or not isinstance(properties, dict):
                continue

            geom = shapely_shape(geometry)
            if geom.is_empty:
                continue

            kind = _GEOMETRY_KIND_BY_SHAPELY_TYPE.get(geom.geom_type)
            if kind != expected_kind:
                skipped_geometry_mismatch += 1
                continue

            if spec.admin_code_property is not None:
                prefecture = admin_code_prefecture(properties.get(spec.admin_code_property))
                if prefecture != batch.prefecture_code:
                    out_of_prefecture_dropped += 1
                    continue

            if dedup_property is not None:
                key = properties.get(dedup_property)
                if key is not None:
                    if key in seen_keys:
                        duplicate_skipped += 1
                        continue
                    seen_keys.add(key)

            mesh_code = None
            if spec.mesh_code_property is not None:
                mesh_code_value = properties.get(spec.mesh_code_property)
                mesh_code = str(mesh_code_value) if mesh_code_value is not None else None

            rows.append(
                {
                    "layer_type": batch.layer_type,
                    "prefecture_code": batch.prefecture_code,
                    "mesh_code": mesh_code,
                    "geom": f"SRID=4326;{geom.wkt}",
                    "properties": properties,
                    "import_batch_id": batch.id,
                }
            )

            if len(rows) >= BATCH_INSERT_SIZE:
                flush_rows()
                job_service.checkpoint(session, job.id, final=True)
                session.commit()

        # 進捗更新はタイル20枚ごとに留める(大きな都道府県は数千タイルに
        # なりうるため、毎タイルの commit は無駄にDBへ負荷をかける)。
        if index % 20 == 0 or index == total_tiles:
            progress(
                f"タイル取得中({index}/{total_tiles})",
                min(95, 1 + int(94 * index / max(total_tiles, 1))),
            )

    flush_rows()

    batch.status = "completed"
    batch.row_count = inserted
    session.flush()

    if out_of_prefecture_dropped or skipped_geometry_mismatch or duplicate_skipped:
        logger.info(
            "gis fetch: rows filtered",
            extra={
                "extra_fields": {
                    "batch_id": batch.id,
                    "out_of_prefecture_dropped": out_of_prefecture_dropped,
                    "skipped_geometry_mismatch": skipped_geometry_mismatch,
                    "duplicate_skipped": duplicate_skipped,
                }
            },
        )

    progress("完了", 100)
    return {
        "batch_id": batch.id,
        "row_count": inserted,
        "skipped_geometry_mismatch": skipped_geometry_mismatch,
        "out_of_prefecture_dropped": out_of_prefecture_dropped,
        "duplicate_skipped": duplicate_skipped,
        # admin_code_property が無い種別は都道府県境界を矩形で近似している
        # ため、隣接都道府県のデータがごく僅かに混入しうることを明示する
        "boundary_approximate": spec.admin_code_property is None,
    }


def fail_import(session: Session, *, job: Job, batch: GisImportBatch, error: Exception) -> None:
    """取り込み失敗を記録する(`import_service.fail_import` と同じ方針)。"""
    if isinstance(error, AppError):
        code = error.code
        message = error.message
    else:
        code = "INTERNAL_ERROR"
        message = "取り込み中に予期しないエラーが発生しました。管理者に連絡してください。"

    if not job_service.can_finish(session, job):
        return
    if isinstance(error, job_service.JobCancelledError):
        job_service.mark_canceled(session, job)
        message = "キャンセルされました。"
    else:
        job_service.mark_failed(session, job, code=code, message=message)
    session.execute(delete(GisFeature).where(GisFeature.import_batch_id == batch.id))
    batch.status = "failed"
    batch.error_message = message
    session.flush()


def list_batches(session: Session, *, page: int, page_size: int) -> Page[GisImportBatch]:
    statement = select(GisImportBatch).order_by(GisImportBatch.created_at.desc())
    return paginate(session, statement, page=page, page_size=page_size, count=True)


def get_batch(session: Session, batch_id: int) -> GisImportBatch:
    batch = session.get(GisImportBatch, batch_id)
    if batch is None:
        raise NotFoundError("取り込み履歴が見つかりません。")
    return batch


def delete_batch(session: Session, batch_id: int, *, actor: User) -> None:
    """batch 単位で取り込みをやり直せるようにする。

    行数が数万〜数十万になりうるため、ORM のカスケード(全行をロードして
    1 件ずつ削除)を避け、`gis_features` を一括 DELETE してから batch 行を
    削除する。

    **紐づく Job がまだ待機中/実行中なら、一緒に失敗扱いにする。** これを
    しないと、batch だけが消えて Job だけが `queued`/`running` のまま
    孤立し、`ensure_no_running` が永久にブロックされ続ける(この関数の
    存在意義である「やり直し」ができなくなる)。
    """
    batch = get_batch(session, batch_id)

    stuck_jobs = session.scalars(
        select(Job).where(Job.type == "IMPORT_GIS_LAYER", Job.status.in_(("queued", "running")))
    ).all()
    for job in stuck_jobs:
        if job.params.get("batch_id") == batch_id:
            job_service.mark_failed(
                session, job, code="NOT_FOUND", message="取り込み履歴が削除されたため中断しました。"
            )

    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        entity_type="gis_import_batches",
        entity_id=batch.id,
        summary=(
            f"GIS分析レイヤ {batch.layer_type}（都道府県 {batch.prefecture_code}）の取り込みを削除"
        ),
        before=_batch_snapshot(batch),
    )
    session.execute(delete(GisFeature).where(GisFeature.import_batch_id == batch_id))
    session.delete(batch)
    session.flush()


__all__ = [
    "PREFECTURE_CODES",
    "delete_batch",
    "fail_import",
    "get_batch",
    "list_batches",
    "prepare_fetch",
    "prepare_import",
    "run_fetch",
    "run_import",
    "validate_layer_type",
    "validate_prefecture_code",
]
