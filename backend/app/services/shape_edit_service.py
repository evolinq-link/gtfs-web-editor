"""Shape の点列編集（要件20 / 21 / 23 / 設計書 H-3・H-4）。

**Shape は複数の Trip で共有される。** これが編集の中心的な難所である。
1 便の経路を直したつもりで、同じ形状を使う 34 便すべてを書き換えてしまう
事故を防ぐため、保存の既定を「新しい Shape を作って対象 Trip だけ差し替える」
（`mode=new_shape`）にしている（API 設計 6-6）。

`shape_dist_traveled` は要件23 が「不用意に書き換えない」ことを求めているので、
再計算は**別操作**にし、既定を `dry_run` にする。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError, ValidationError
from app.gtfs.tables import TABLES
from app.models.dataset import Dataset
from app.models.gtfs.core import Shape, ShapePoint, Trip
from app.models.user import User
from app.services import audit_service, dataset_service, id_generator

# 1 Shape の点数の上限。経路探索の生結果は数千点になるため上限を設ける
MAX_POINTS = 20_000
# 再計算の preview に載せる行数
PREVIEW_LIMIT = 50


def _get_shape(session: Session, dataset: Dataset, pk: int, *, for_update: bool = False) -> Shape:
    statement = select(Shape).where(Shape.pk == pk, Shape.dataset_id == dataset.id)
    if for_update:
        statement = statement.with_for_update()
    shape = session.execute(statement).scalar_one_or_none()
    if shape is None:
        raise NotFoundError("形状が見つかりません。", details={"shape_pk": pk})
    return shape


def _check_version(shape: Shape, expected: int | None) -> None:
    if expected is None:
        raise ValidationError("version を指定してください。", details={"field": "version"})
    if shape.version != expected:
        raise ConflictError(
            "この形状は他の利用者によって更新されています。",
            code="VERSION_CONFLICT",
            details={
                "expected_version": expected,
                "current_version": shape.version,
                "shape_pk": shape.pk,
            },
        )


def usage(session: Session, dataset: Dataset, pk: int) -> dict[str, Any]:
    """この形状を使っている Trip の一覧（API 設計 6-6）。

    **保存前にこれを見せる。** 「この形状は 34 便で共有されています」と
    分かっていれば、上書きか新規作成かを利用者が選べる。
    """
    shape = _get_shape(session, dataset, pk)

    rows = session.execute(
        select(Trip.pk, Trip.trip_id, Trip.trip_headsign)
        .where(Trip.shape_pk == pk)
        .order_by(Trip.trip_id)
        .limit(200)
    ).all()
    total = session.scalar(select(func.count()).select_from(Trip).where(Trip.shape_pk == pk)) or 0

    return {
        "shape": {
            "pk": shape.pk,
            "shape_id": shape.shape_id,
            "point_count": shape.point_count,
            "total_distance_m": (
                float(shape.total_distance_m) if shape.total_distance_m is not None else None
            ),
            "dist_unit": shape.dist_unit,
            "version": shape.version,
        },
        "trip_count": int(total),
        "shared": int(total) > 1,
        "trips": [{"pk": int(row[0]), "trip_id": row[1], "trip_headsign": row[2]} for row in rows],
        "trips_truncated": int(total) > len(rows),
    }


def _refresh_geometry(session: Session, shape_pk: int, *, tolerance_deg: float) -> None:
    """`geom` と集計値を作り直す（設計書 D-8）。

    真実は `shape_points` 側なので、派生データはここで SQL 1 文で作る。
    Import と同じ規則で作るため、簡略化の許容誤差も同じ値を使う。
    """
    session.execute(
        text(
            """
            WITH agg AS (
                SELECT p.shape_pk,
                       count(*) AS point_count,
                       ST_MakeLine(
                           ST_SetSRID(ST_MakePoint(p.shape_pt_lon, p.shape_pt_lat), 4326)
                           ORDER BY p.shape_pt_sequence
                       ) AS line
                  FROM shape_points AS p
                 WHERE p.shape_pk = :pk
                 GROUP BY p.shape_pk
            )
            UPDATE shapes AS s
               SET point_count = agg.point_count,
                   geom = CASE WHEN agg.point_count >= 2 THEN agg.line END,
                   geom_simplified = CASE
                       WHEN agg.point_count >= 2
                       THEN ST_SimplifyPreserveTopology(agg.line, :tolerance)
                   END,
                   total_distance_m = CASE
                       WHEN agg.point_count >= 2 THEN ST_Length(agg.line::geography)
                   END,
                   geom_stale = false
              FROM agg
             WHERE s.pk = agg.shape_pk
            """
        ),
        {"pk": shape_pk, "tolerance": tolerance_deg},
    )


def replace_points(
    session: Session,
    dataset: Dataset,
    pk: int,
    *,
    version: int | None,
    points: list[dict[str, Any]],
    mode: str = "new_shape",
    new_shape_id: str | None = None,
    apply_to_trip_pk: int | None = None,
    recalc_dist: bool = False,
    actor: User | None = None,
) -> dict[str, Any]:
    """点列を全置換する（要件20・21 の保存口 / API 設計 6-6）。

    `mode` の既定を `new_shape` にしているのが要点である。共有されている形状を
    既定で上書きすると、1 便を直したつもりで他の便の経路も変わる。上書きは
    利用者が `overwrite` を明示したときだけ行う。
    """
    dataset_service.ensure_editable(dataset)
    shape = _get_shape(session, dataset, pk, for_update=True)
    _check_version(shape, version)

    if mode not in ("new_shape", "overwrite"):
        raise ValidationError(
            "mode は new_shape または overwrite です。",
            details={"field": "mode", "value": mode},
        )
    if len(points) < 2:
        raise ValidationError(
            "形状には 2 点以上が必要です。",
            details={"field": "points", "count": len(points)},
        )
    if len(points) > MAX_POINTS:
        raise ValidationError(
            f"点が多すぎます（上限 {MAX_POINTS:,}）。簡略化してから保存してください。",
            details={"count": len(points), "limit": MAX_POINTS},
        )

    trip_count = (
        session.scalar(select(func.count()).select_from(Trip).where(Trip.shape_pk == pk)) or 0
    )

    target_shape = shape
    created_shape = False

    if mode == "new_shape":
        if apply_to_trip_pk is None:
            raise ValidationError(
                "mode=new_shape では apply_to_trip_pk が必要です（どの便を新しい形状へ向けるか）。",
                details={"field": "apply_to_trip_pk"},
            )
        trip = session.execute(
            select(Trip).where(Trip.pk == apply_to_trip_pk, Trip.dataset_id == dataset.id)
        ).scalar_one_or_none()
        if trip is None:
            raise ValidationError(
                "差し替える便が見つかりません。",
                details={"field": "apply_to_trip_pk", "value": apply_to_trip_pk},
            )

        info = TABLES["shapes"]
        if new_shape_id is None:
            generated = id_generator.next_copy_id(
                session, info, dataset.id, shape.shape_id, suffix="_2"
            )
            shape_id = generated.value
            rule = generated.rule
        else:
            shape_id = new_shape_id
            rule = "explicit"
            exists = session.scalar(
                select(func.count())
                .select_from(Shape)
                .where(Shape.dataset_id == dataset.id, Shape.shape_id == shape_id)
            )
            if exists:
                raise ConflictError(
                    f"shape_id が重複しています: {shape_id}",
                    code="DUPLICATE_GTFS_ID",
                    details={"table": "shapes", "value": shape_id},
                )

        target_shape = Shape(
            dataset_id=dataset.id,
            shape_id=shape_id,
            dist_unit=shape.dist_unit,
            point_count=0,
            extra_fields=dict(shape.extra_fields or {}),
            created_by=actor.id if actor else None,
            updated_by=actor.id if actor else None,
        )
        session.add(target_shape)
        session.flush()
        created_shape = True
        trip.shape_pk = target_shape.pk
        trip.raw_shape_id = None
        trip.version += 1
    else:
        rule = "overwrite"

    # --- 点列を差し替える -----------------------------------------------------
    before_count = (
        session.scalar(
            select(func.count())
            .select_from(ShapePoint)
            .where(ShapePoint.shape_pk == target_shape.pk)
        )
        or 0
    )
    session.execute(delete(ShapePoint).where(ShapePoint.shape_pk == target_shape.pk))

    prepared: list[dict[str, Any]] = []
    for index, item in enumerate(points, start=1):
        lat = item.get("shape_pt_lat")
        lon = item.get("shape_pt_lon")
        if not isinstance(lat, int | float) or not isinstance(lon, int | float):
            raise ValidationError(
                "各点には shape_pt_lat / shape_pt_lon が必要です。",
                details={"index": index},
            )
        if not (-90 <= float(lat) <= 90) or not (-180 <= float(lon) <= 180):
            raise ValidationError(
                "座標が範囲外です。",
                details={"index": index, "shape_pt_lat": lat, "shape_pt_lon": lon},
            )
        prepared.append(
            {
                "shape_pk": target_shape.pk,
                # **順序は配列順から 1 起点で採番する。** 利用者に連番を
                # 管理させない（stop_times と同じ方針 / API 設計 6-4）
                "shape_pt_sequence": index,
                "shape_pt_lat": float(lat),
                "shape_pt_lon": float(lon),
                "shape_dist_traveled": item.get("shape_dist_traveled"),
                "extra_fields": {},
            }
        )

    session.execute(insert(ShapePoint), prepared)

    from app.gtfs.loader.importer import SIMPLIFY_TOLERANCE_DEG

    _refresh_geometry(session, target_shape.pk, tolerance_deg=SIMPLIFY_TOLERANCE_DEG)

    if not created_shape:
        target_shape.version += 1
    if actor is not None:
        target_shape.updated_by = actor.id
    session.flush()
    session.refresh(target_shape)

    recalculated: dict[str, Any] | None = None
    if recalc_dist:
        recalculated = recalc_shape_dist(
            session,
            dataset,
            target_shape.pk,
            version=target_shape.version,
            dry_run=False,
            actor=actor,
        )

    counts = dict(dataset.row_counts or {})
    counts["shape_points"] = max(
        0, int(counts.get("shape_points", 0)) - int(before_count) + len(prepared)
    )
    if created_shape:
        counts["shapes"] = int(counts.get("shapes", 0)) + 1
    dataset.row_counts = counts
    session.flush()

    audit_service.record(
        session,
        action="GENERATE_SHAPE",
        actor=actor,
        dataset=dataset,
        entity_type="shapes",
        entity_id=target_shape.pk,
        entity_gtfs_id=target_shape.shape_id,
        summary=(
            f"形状 {target_shape.shape_id} の点列を保存（{len(prepared)} 点 / mode={mode}"
            + (f" / 元 {shape.shape_id} を共有していた便 {trip_count} 件" if trip_count else "")
            + "）"
        ),
        before={"shape_id": shape.shape_id, "points": int(before_count)},
        after={
            "shape_id": target_shape.shape_id,
            "points": len(prepared),
            "mode": mode,
            "created_shape": created_shape,
        },
    )

    return {
        "shape": {
            "pk": target_shape.pk,
            "shape_id": target_shape.shape_id,
            "point_count": target_shape.point_count,
            "total_distance_m": (
                float(target_shape.total_distance_m)
                if target_shape.total_distance_m is not None
                else None
            ),
            "dist_unit": target_shape.dist_unit,
            "version": target_shape.version,
        },
        "mode": mode,
        "created_shape": created_shape,
        "id_generation": {"rule": rule},
        "replaced_points": int(before_count),
        "applied_to_trip_pk": apply_to_trip_pk if mode == "new_shape" else None,
        # 上書きした場合は影響した便の数を必ず返す（黙って広く変えない）
        "affected_trips": int(trip_count) if mode == "overwrite" else 1,
        "recalculated_dist": recalculated,
    }


def recalc_shape_dist(
    session: Session,
    dataset: Dataset,
    pk: int,
    *,
    version: int | None,
    dry_run: bool = True,
    actor: User | None = None,
) -> dict[str, Any]:
    """`shape_points.shape_dist_traveled` を測地距離の累積で再計算する（要件23）。

    **既定は `dry_run`。** 要件23 が「不用意に書き換えない」「アルゴリズムと
    影響範囲を明確化する」と求めているため、算出方法（`cumulative_geodesic`）と
    件数を必ず返す。単位は `shapes.dist_unit`（取り込み時に推定した単位）へ
    合わせる。元フィードが km なら km で書き戻す（要件23 の一貫性）。
    """
    dataset_service.ensure_editable(dataset)
    shape = _get_shape(session, dataset, pk, for_update=not dry_run)
    if not dry_run:
        _check_version(shape, version)

    unit = shape.dist_unit or "m"
    divisor = {"m": 1.0, "km": 1000.0, "mi": 1609.344, "ft": 0.3048}.get(unit)
    if divisor is None:
        raise ValidationError(
            f"距離の単位を判別できません（dist_unit={shape.dist_unit}）。"
            "先に単位を設定してください。",
            details={"dist_unit": shape.dist_unit},
        )

    rows = session.execute(
        text(
            """
            SELECT shape_pt_sequence,
                   shape_dist_traveled,
                   sum(step) OVER (ORDER BY shape_pt_sequence) AS cumulative_m
              FROM (
                    SELECT shape_pt_sequence,
                           shape_dist_traveled,
                           coalesce(
                               ST_Distance(
                                   ST_SetSRID(
                                       ST_MakePoint(shape_pt_lon, shape_pt_lat), 4326
                                   )::geography,
                                   lag(
                                       ST_SetSRID(
                                           ST_MakePoint(shape_pt_lon, shape_pt_lat), 4326
                                       )::geography
                                   ) OVER (ORDER BY shape_pt_sequence)
                               ), 0
                           ) AS step
                      FROM shape_points
                     WHERE shape_pk = :pk
                   ) AS steps
             ORDER BY shape_pt_sequence
            """
        ),
        {"pk": pk},
    ).all()

    if len(rows) < 2:
        raise ValidationError("点が 2 点未満のため距離を計算できません。", details={"shape_pk": pk})

    preview = [
        {
            "shape_pt_sequence": int(row[0]),
            "before": float(row[1]) if row[1] is not None else None,
            "after": round(float(row[2]) / divisor, 3),
        }
        for row in rows[:PREVIEW_LIMIT]
    ]

    result: dict[str, Any] = {
        "dry_run": dry_run,
        "algorithm": "cumulative_geodesic",
        "unit": unit,
        "affected_rows": len(rows),
        "preview": preview,
        "preview_truncated": len(rows) > PREVIEW_LIMIT,
        "warnings": [],
    }

    if dry_run:
        return result

    session.execute(
        text(
            """
            WITH steps AS (
                SELECT shape_pt_sequence,
                       coalesce(
                           ST_Distance(
                               ST_SetSRID(
                                   ST_MakePoint(shape_pt_lon, shape_pt_lat), 4326
                               )::geography,
                               lag(
                                   ST_SetSRID(
                                       ST_MakePoint(shape_pt_lon, shape_pt_lat), 4326
                                   )::geography
                               ) OVER (ORDER BY shape_pt_sequence)
                           ), 0
                       ) AS step
                  FROM shape_points
                 WHERE shape_pk = :pk
            ), cumulative AS (
                SELECT shape_pt_sequence,
                       sum(step) OVER (ORDER BY shape_pt_sequence) AS distance_m
                  FROM steps
            )
            UPDATE shape_points AS p
               SET shape_dist_traveled = round((c.distance_m / :divisor)::numeric, 3)
              FROM cumulative AS c
             WHERE p.shape_pk = :pk AND p.shape_pt_sequence = c.shape_pt_sequence
            """
        ),
        {"pk": pk, "divisor": divisor},
    )

    shape.version += 1
    if actor is not None:
        shape.updated_by = actor.id
    session.flush()

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="shape_points",
        entity_id=pk,
        entity_gtfs_id=shape.shape_id,
        summary=(
            f"形状 {shape.shape_id} の距離を再計算（{len(rows)} 点 / 単位 {unit} / "
            "算出方法 cumulative_geodesic）"
        ),
        after={"algorithm": "cumulative_geodesic", "unit": unit, "rows": len(rows)},
    )

    result["applied"] = True
    result["shape_version"] = shape.version
    return result


__all__ = [
    "MAX_POINTS",
    "recalc_shape_dist",
    "replace_points",
    "usage",
]
