"""Shape 候補の生成と点列の簡略化（要件21 / 23 / 設計書 H-3）。

**DB を変更しない。** ここが返すのは候補（Preview）であり、保存は Shape 編集
API が明示的に行う（要件22）。
"""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import NotFoundError, ValidationError
from app.integrations.routing import RouteResult, Waypoint, get_routing_adapter
from app.integrations.routing.fake import haversine_m
from app.models.dataset import Dataset
from app.models.gtfs.core import Stop, StopTime, Trip

# 緯度 1 度 ≒ 111km。メートル指定の許容誤差を度へ換算する
METERS_PER_DEGREE = 111_000.0


def _perpendicular_distance_m(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> float:
    """線分からの距離（メートル）。簡略化の判定に使う。

    経度は緯度に応じて縮むため、緯度で補正してから平面近似する。日本の
    緯度なら十分な精度で、球面距離を毎回解くより速い。
    """
    if start == end:
        return haversine_m(
            Waypoint(lat=point[1], lon=point[0]), Waypoint(lat=start[1], lon=start[0])
        )

    scale = math.cos(math.radians(point[1]))
    px, py = point[0] * scale, point[1]
    ax, ay = start[0] * scale, start[1]
    bx, by = end[0] * scale, end[1]

    dx, dy = bx - ax, by - ay
    length_squared = dx * dx + dy * dy
    ratio = (
        0.0
        if length_squared == 0
        else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_squared))
    )

    nearest_x = ax + ratio * dx
    nearest_y = ay + ratio * dy
    return math.hypot(px - nearest_x, py - nearest_y) * METERS_PER_DEGREE


def simplify(
    coordinates: list[tuple[float, float]], tolerance_m: float
) -> list[tuple[float, float]]:
    """Douglas-Peucker で点を間引く（設計書 H-3）。

    経路探索の結果は 1 本で数百〜数千点になる。shapes.txt へそのまま入れると
    Export のサイズと編集の扱いにくさに跳ね返るため、**保存前に減らせる手段**を
    用意する。端点は必ず残す。
    """
    if tolerance_m <= 0 or len(coordinates) < 3:
        return coordinates

    keep = [False] * len(coordinates)
    keep[0] = True
    keep[-1] = True
    stack = [(0, len(coordinates) - 1)]

    while stack:
        start_index, end_index = stack.pop()
        if end_index <= start_index + 1:
            continue

        farthest = -1
        farthest_distance = 0.0
        for index in range(start_index + 1, end_index):
            distance = _perpendicular_distance_m(
                coordinates[index], coordinates[start_index], coordinates[end_index]
            )
            if distance > farthest_distance:
                farthest = index
                farthest_distance = distance

        if farthest_distance > tolerance_m and farthest > 0:
            keep[farthest] = True
            stack.append((start_index, farthest))
            stack.append((farthest, end_index))

    return [point for point, keeping in zip(coordinates, keep, strict=True) if keeping]


def simplify_result(result: RouteResult, tolerance_m: float | None) -> dict[str, Any]:
    """経路探索の結果を応答へ。簡略化したら内訳を添える。"""
    payload = result.to_dict()

    if tolerance_m is None or tolerance_m <= 0:
        payload["simplification"] = None
        return payload

    original = len(result.coordinates)
    reduced = simplify(result.coordinates, tolerance_m)
    payload["geometry"] = {
        "type": "LineString",
        "coordinates": [[lon, lat] for lon, lat in reduced],
    }
    payload["point_count"] = len(reduced)
    # **どれだけ減らしたかを返す。** 黙って間引くと「点が消えた」に見える
    payload["simplification"] = {
        "input_points": original,
        "output_points": len(reduced),
        "tolerance_m": tolerance_m,
    }
    return payload


def _straight_line(usable: list[Any]) -> RouteResult:
    """停留所を直線で結んだだけの結果（要件21 / エンジン不要）。

    **軽い下書きを既定にする。** 経路探索エンジンの設定（利用者ごとの API
    キー）を待たせず、常に成立する形状をまず作れるようにする。道路に沿った
    形へ直したければ、下書きに対する「道路で結ぶ」「道路に沿わせる」を
    後から適用すればよい（同じ下書きに重ねて効く / 要件22）。
    """
    coordinates = [(float(row[4]), float(row[3])) for row in usable]
    distance_m = sum(
        haversine_m(
            Waypoint(lat=float(usable[index][3]), lon=float(usable[index][4])),
            Waypoint(lat=float(usable[index + 1][3]), lon=float(usable[index + 1][4])),
        )
        for index in range(len(usable) - 1)
    )
    return RouteResult(
        coordinates=coordinates,
        distance_m=distance_m,
        duration_s=0.0,
        engine="straight_line",
        costing="straight_line",
        warnings=[
            {
                "code": "STRAIGHT_LINE",
                "message": "停留所を直線で結んだだけの下書きです。道路には沿っていません。",
            }
        ],
    )


def generate(
    session: Session,
    dataset: Dataset,
    trip_pk: int,
    *,
    costing: str,
    mode: str = "route",
    user_api_key: str | None = None,
    from_stop_sequence: int | None = None,
    to_stop_sequence: int | None = None,
    simplify_tolerance_m: float | None = None,
) -> dict[str, Any]:
    """Trip の停留所列から Shape 候補を作る（API 設計 7章）。"""
    trip = session.execute(
        select(Trip).where(Trip.pk == trip_pk, Trip.dataset_id == dataset.id)
    ).scalar_one_or_none()
    if trip is None:
        raise NotFoundError("Trip が見つかりません。", details={"trip_pk": trip_pk})

    statement = (
        select(StopTime.stop_sequence, Stop.pk, Stop.stop_name, Stop.stop_lat, Stop.stop_lon)
        .join(Stop, Stop.pk == StopTime.stop_pk)
        .where(StopTime.trip_pk == trip_pk)
        .order_by(StopTime.stop_sequence)
    )
    if from_stop_sequence is not None:
        statement = statement.where(StopTime.stop_sequence >= from_stop_sequence)
    if to_stop_sequence is not None:
        statement = statement.where(StopTime.stop_sequence <= to_stop_sequence)

    rows = session.execute(statement).all()
    usable = [row for row in rows if row[3] is not None and row[4] is not None]

    if len(usable) < 2:
        raise ValidationError(
            "座標を持つ停留所が 2 つ以上必要です。",
            details={
                "trip_pk": trip_pk,
                "stops_found": len(rows),
                "stops_with_coordinates": len(usable),
                # 座標が無い停留所は地図にも出ないため、原因を名指しする
                "stops_without_coordinates": [
                    {"stop_sequence": int(row[0]), "stop_pk": int(row[1]), "stop_name": row[2]}
                    for row in rows
                    if row[3] is None or row[4] is None
                ][:20],
            },
        )

    if mode == "straight_line":
        result = _straight_line(usable)
    else:
        adapter = get_routing_adapter(user_api_key)
        result = adapter.route(
            [Waypoint(lat=float(row[3]), lon=float(row[4])) for row in usable],
            costing=costing,
        )

    payload = simplify_result(result, simplify_tolerance_m)
    payload["waypoints_used"] = [
        {"stop_sequence": int(row[0]), "stop_pk": int(row[1]), "stop_name": row[2]}
        for row in usable
    ]
    payload["trip"] = {"pk": trip.pk, "trip_id": trip.trip_id}
    return payload


__all__ = ["generate", "simplify", "simplify_result"]
