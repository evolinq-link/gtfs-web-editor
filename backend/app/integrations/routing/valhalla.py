"""Valhalla 経路探索（設計書 C-5 / Q12）。

Valhalla を既定に選んだのは `bus` costing を標準で持つためである（設計書 C-5）。
OSRM は車用プロファイルの調整が必要になる。

**タイル生成が重いため `docker compose` の profile で任意起動にする**（Q12）。
未起動でも `configured: false` を返し、手動 Shape 編集は影響を受けない。
"""

from __future__ import annotations

from typing import Any

import httpx

from app.integrations.routing.base import (
    Capabilities,
    Costing,
    RouteLeg,
    RouteResult,
    RoutingAdapter,
    RoutingEngineError,
    RoutingNoRouteError,
    RoutingTooManyWaypointsError,
    Waypoint,
)
from app.logging import get_logger

logger = get_logger(__name__)

MAX_WAYPOINTS = 50

COSTINGS = (
    Costing("bus", "バス"),
    Costing("auto", "自動車"),
    Costing("pedestrian", "徒歩"),
    Costing("bicycle", "自転車"),
)


def decode_polyline6(encoded: str) -> list[tuple[float, float]]:
    """Valhalla の polyline6 を [経度, 緯度] の列へ復号する。

    Google の polyline と同じ方式で、精度が 1e-6（Google は 1e-5）。
    **精度を取り違えると日本のデータが赤道付近へ飛ぶ**ため定数を明示する。
    """
    coordinates: list[tuple[float, float]] = []
    index = 0
    lat = 0
    lon = 0
    length = len(encoded)

    while index < length:
        for target in ("lat", "lon"):
            shift = 0
            result = 0
            while index < length:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if target == "lat":
                lat += delta
            else:
                lon += delta
        coordinates.append((lon / 1e6, lat / 1e6))

    return coordinates


class ValhallaAdapter(RoutingAdapter):
    name = "valhalla"

    def __init__(self, base_url: str, *, timeout: float = 30.0, costing: str = "bus") -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._default_costing = costing

    def capabilities(self) -> Capabilities:
        """接続確認まで行う。**未到達なら configured: false を返す。**

        例外にしないのは、画面が「経路探索は使えないが編集はできる」状態を
        描けるようにするためである（設計書 H-1）。
        """
        try:
            response = httpx.get(f"{self._base_url}/status", timeout=5.0)
            reachable = response.status_code < 500
        except httpx.HTTPError as exc:
            logger.info(
                "routing engine unreachable",
                extra={"extra_fields": {"engine": self.name, "error": type(exc).__name__}},
            )
            return Capabilities(
                engine=self.name,
                configured=False,
                reason="経路探索エンジンに接続できません。",
            )

        return Capabilities(
            engine=self.name,
            configured=reachable,
            costings=COSTINGS,
            default_costing=self._default_costing,
            supports_map_matching=True,
            supports_exclusions=True,
            max_waypoints=MAX_WAYPOINTS,
            reason=None if reachable else "経路探索エンジンが応答しません。",
        )

    def route(
        self,
        waypoints: list[Waypoint],
        *,
        costing: str,
        exclude_locations: list[Waypoint] | None = None,
    ) -> RouteResult:
        if len(waypoints) < 2:
            raise RoutingNoRouteError("経路探索には 2 地点以上が必要です。")
        if len(waypoints) > MAX_WAYPOINTS:
            raise RoutingTooManyWaypointsError(
                f"経由地は {MAX_WAYPOINTS} 件までです。",
                details={"waypoints": len(waypoints), "max_waypoints": MAX_WAYPOINTS},
            )

        payload: dict[str, Any] = {
            "locations": [
                {"lat": point.lat, "lon": point.lon, "type": point.type} for point in waypoints
            ],
            "costing": costing,
            "directions_options": {"units": "kilometers"},
        }
        if exclude_locations:
            payload["exclude_locations"] = [
                {"lat": point.lat, "lon": point.lon} for point in exclude_locations
            ]

        try:
            response = httpx.post(f"{self._base_url}/route", json=payload, timeout=self._timeout)
        except httpx.TimeoutException as exc:
            raise RoutingEngineError(
                "経路探索がタイムアウトしました。",
                code="ROUTING_TIMEOUT",
                http_status=504,
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "routing request failed",
                extra={"extra_fields": {"engine": self.name, "error": type(exc).__name__}},
            )
            raise RoutingEngineError() from exc

        if response.status_code == 400:
            # Valhalla は「経路なし」も 400 で返す。内部メッセージは外へ出さない
            logger.info(
                "routing found no path",
                extra={"extra_fields": {"engine": self.name, "status": response.status_code}},
            )
            raise RoutingNoRouteError(
                "指定した地点を結ぶ経路が見つかりませんでした。",
                details={"waypoints": len(waypoints)},
            )
        if response.status_code >= 400:
            logger.warning(
                "routing engine error",
                extra={"extra_fields": {"engine": self.name, "status": response.status_code}},
            )
            raise RoutingEngineError()

        return self._parse(response.json(), costing)

    def _parse(self, body: Any, costing: str) -> RouteResult:
        trip = body.get("trip") if isinstance(body, dict) else None
        if not isinstance(trip, dict) or not trip.get("legs"):
            raise RoutingEngineError("経路探索の応答を解釈できませんでした。")

        coordinates: list[tuple[float, float]] = []
        legs: list[RouteLeg] = []

        for leg in trip["legs"]:
            shape = leg.get("shape")
            if isinstance(shape, str):
                points = decode_polyline6(shape)
                # 区間の継ぎ目で同じ点が 2 度入るのを避ける
                if coordinates and points and coordinates[-1] == points[0]:
                    points = points[1:]
                coordinates.extend(points)

            summary = leg.get("summary") or {}
            legs.append(
                RouteLeg(
                    # Valhalla は km で返す（units=kilometers）
                    distance_m=float(summary.get("length", 0.0)) * 1000.0,
                    duration_s=float(summary.get("time", 0.0)),
                )
            )

        summary = trip.get("summary") or {}
        return RouteResult(
            coordinates=coordinates,
            distance_m=float(summary.get("length", 0.0)) * 1000.0,
            duration_s=float(summary.get("time", 0.0)),
            legs=legs,
            engine=self.name,
            costing=costing,
        )

    def match(self, points: list[Waypoint], *, costing: str) -> RouteResult:
        """`trace_route` でマップマッチングする。"""
        payload = {
            "shape": [{"lat": point.lat, "lon": point.lon} for point in points],
            "costing": costing,
            "shape_match": "map_snap",
        }
        try:
            response = httpx.post(
                f"{self._base_url}/trace_route", json=payload, timeout=self._timeout
            )
        except httpx.HTTPError as exc:
            raise RoutingEngineError() from exc

        if response.status_code >= 400:
            raise RoutingNoRouteError("与えた点列に沿う経路が見つかりませんでした。")

        return self._parse(response.json(), costing)


__all__ = ["COSTINGS", "MAX_WAYPOINTS", "ValhallaAdapter", "decode_polyline6"]
