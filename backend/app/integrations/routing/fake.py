"""テスト用の経路探索（設計書 J-1 の受入条件）。

**外部サービスも DB も使わずに経路探索の流れをテストできること**が目的である。
実エンジンを必要とすると、経路探索まわりのテストが CI で動かせない。

返す形は実エンジンと同じ契約に従う。地点間を直線で補間し、測地距離から
所要時間を概算する。**道路には従わない**ので、これを本番で使ってはいけない。
"""

from __future__ import annotations

import math

from app.integrations.routing.base import (
    Capabilities,
    Costing,
    RouteLeg,
    RouteResult,
    RoutingAdapter,
    RoutingNoRouteError,
    RoutingTooManyWaypointsError,
    Waypoint,
)

# 区間ごとの補間点数。実エンジンの「点が増える」性質を再現する
POINTS_PER_LEG = 8
MAX_WAYPOINTS = 50

# 概算に使う速度（m/s）。バス 20km/h、自動車 40km/h 相当
SPEED_BY_COSTING = {"bus": 20_000 / 3_600, "auto": 40_000 / 3_600, "pedestrian": 1.4}


def haversine_m(a: Waypoint, b: Waypoint) -> float:
    """2 点間の測地距離（メートル）。"""
    radius = 6_371_000.0
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    delta_lat = lat2 - lat1
    delta_lon = math.radians(b.lon - a.lon)
    h = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * radius * math.asin(min(1.0, math.sqrt(h)))


class FakeRoutingAdapter(RoutingAdapter):
    """直線補間で経路を返す。テストと開発時の動作確認に使う。"""

    name = "fake"

    def capabilities(self) -> Capabilities:
        return Capabilities(
            engine=self.name,
            configured=True,
            costings=(
                Costing("bus", "バス"),
                Costing("auto", "自動車"),
                Costing("pedestrian", "徒歩"),
            ),
            default_costing="bus",
            supports_map_matching=True,
            supports_exclusions=False,
            max_waypoints=MAX_WAYPOINTS,
            reason="テスト用のエンジンです（道路に従いません）。",
        )

    def route(
        self,
        waypoints: list[Waypoint],
        *,
        costing: str,
        exclude_locations: list[Waypoint] | None = None,
    ) -> RouteResult:
        if len(waypoints) < 2:
            raise RoutingNoRouteError(
                "経路探索には 2 地点以上が必要です。",
                details={"waypoints": len(waypoints)},
            )
        if len(waypoints) > MAX_WAYPOINTS:
            raise RoutingTooManyWaypointsError(
                f"経由地は {MAX_WAYPOINTS} 件までです。",
                details={"waypoints": len(waypoints), "max_waypoints": MAX_WAYPOINTS},
            )

        speed = SPEED_BY_COSTING.get(costing, SPEED_BY_COSTING["bus"])
        coordinates: list[tuple[float, float]] = []
        legs: list[RouteLeg] = []
        total_distance = 0.0
        total_duration = 0.0

        for index in range(len(waypoints) - 1):
            start = waypoints[index]
            end = waypoints[index + 1]
            distance = haversine_m(start, end)

            if distance == 0:
                # 同じ座標が並ぶフィードは実在する。区間として扱わない
                continue

            for step in range(POINTS_PER_LEG):
                ratio = step / POINTS_PER_LEG
                coordinates.append(
                    (
                        start.lon + (end.lon - start.lon) * ratio,
                        start.lat + (end.lat - start.lat) * ratio,
                    )
                )

            duration = distance / speed
            total_distance += distance
            total_duration += duration
            # `via` は区切らない（設計書 H-2 の waypoint 種別）
            if end.type != "via":
                legs.append(RouteLeg(distance_m=distance, duration_s=duration))

        if not coordinates:
            raise RoutingNoRouteError(
                "地点が重複しているため経路を作れません。",
                details={"between": [0, len(waypoints) - 1]},
            )

        last = waypoints[-1]
        coordinates.append((last.lon, last.lat))

        return RouteResult(
            coordinates=coordinates,
            distance_m=total_distance,
            duration_s=total_duration,
            legs=legs,
            engine=self.name,
            costing=costing,
            warnings=[
                {
                    "code": "FAKE_ENGINE",
                    "message": "テスト用エンジンの結果です。道路形状には従いません。",
                }
            ],
        )

    def match(self, points: list[Waypoint], *, costing: str) -> RouteResult:
        return self.route(points, costing=costing)


__all__ = ["MAX_WAYPOINTS", "FakeRoutingAdapter", "haversine_m"]
