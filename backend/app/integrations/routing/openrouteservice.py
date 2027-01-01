"""OpenRouteService 経路探索（ホスト型 API / 設計書 C-5）。

GraphHopper と同じ「ホスト型 API」の選択肢。**無料枠の条件が明記されている**
（2,500 回/日・40,000 回/月）ことが強み。一方で 2 点、GraphHopper より
できないことがある。

  1. **バス専用のプロファイルが無い。** 大型車向けの `driving-hgv`
     （重量・高さ制限を考慮する）で代用する
  2. **マップマッチング（吸着）が無い。** ORS のマップマッチングは自前ホスト版
     にしかなく、公開 API では提供されていない（`match` は実装しない）

Directions API v2 の `/geojson` 応答を使う。座標がそのまま GeoJSON の
LineString で返るため、Valhalla の polyline6 のような復号処理が要らない。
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

DEFAULT_BASE_URL = "https://api.openrouteservice.org"

# 無料枠の同時実行数（40）を大きく超えない範囲の保守的な値。
# ORS 自体の経由地数の上限はプロファイルにより異なる
MAX_WAYPOINTS = 50

# 画面に出す costing → ORS のプロファイル名（URL パスに入る）
_PROFILES = {
    "bus": "driving-hgv",
    "car": "driving-car",
    "foot": "foot-walking",
    "bike": "cycling-regular",
}

COSTINGS = (
    Costing("bus", "バス（大型車扱い）"),
    Costing("car", "自動車"),
    Costing("foot", "徒歩"),
    Costing("bike", "自転車"),
)


class OpenRouteServiceAdapter(RoutingAdapter):
    name = "openrouteservice"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        costing: str = "bus",
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._default_costing = costing

    def capabilities(self) -> Capabilities:
        """**接続確認はしない**（`GraphHopperAdapter` と同じ理由）。

        無料枠は回数課金（日次 2,500 回）なので、画面を開くたびに確認の
        通信をすると枠を消費する。鍵が無ければ「未構成」、あれば
        「構成済み」を宣言するだけにする。
        """
        if not self._api_key:
            return Capabilities(
                engine=self.name,
                configured=False,
                reason="ROUTING_API_KEY が設定されていません。",
            )
        return Capabilities(
            engine=self.name,
            configured=True,
            costings=COSTINGS,
            default_costing=self._default_costing,
            supports_map_matching=False,
            supports_exclusions=False,
            max_waypoints=MAX_WAYPOINTS,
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
        # ORS の除外地点は多角形（avoid_polygons）で指定する形式で、単純な
        # 地点列とは形が違う。ここでは対応しない（Valhalla だけの機能とする）
        del exclude_locations

        profile = _PROFILES.get(costing, _PROFILES["bus"])
        payload: dict[str, Any] = {
            "coordinates": [[point.lon, point.lat] for point in waypoints],
        }

        try:
            response = httpx.post(
                f"{self._base_url}/v2/directions/{profile}/geojson",
                headers={"Authorization": self._api_key},
                json=payload,
                timeout=self._timeout,
            )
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

        if response.status_code in (401, 403):
            # **鍵の中身はログに残さない。** 状態だけ記録する（要件39）。
            # 403 は鍵違いのほか、無料枠（日次・月次）超過でも返る
            logger.warning(
                "routing engine auth failed",
                extra={"extra_fields": {"engine": self.name, "status": response.status_code}},
            )
            raise RoutingEngineError(
                "経路探索エンジンの認証に失敗しました（API キーまたは利用上限を確認してください）。"
            )
        if response.status_code in (400, 404):
            # **経路が見つからない場合も、不正なパラメータの場合もここに来る。**
            # 応答本文には鍵が含まれないので、理由を診断できるようログにだけ
            # 残す（利用者には出さない — 要件39）
            logger.info(
                "routing found no path",
                extra={
                    "extra_fields": {
                        "engine": self.name,
                        "status": response.status_code,
                        "body": response.text[:500],
                    }
                },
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
        features = body.get("features") if isinstance(body, dict) else None
        if not isinstance(features, list) or not features:
            raise RoutingEngineError("経路探索の応答を解釈できませんでした。")

        feature = features[0]
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        coordinates_raw = geometry.get("coordinates") if isinstance(geometry, dict) else None
        if not isinstance(coordinates_raw, list):
            raise RoutingEngineError("経路探索の応答を解釈できませんでした。")

        coordinates = [(float(lon), float(lat)) for lon, lat in coordinates_raw]

        properties = feature.get("properties") if isinstance(feature, dict) else {}
        summary = (properties or {}).get("summary") or {}
        distance_m = float(summary.get("distance", 0.0))
        duration_s = float(summary.get("duration", 0.0))

        return RouteResult(
            coordinates=coordinates,
            distance_m=distance_m,
            duration_s=duration_s,
            legs=[RouteLeg(distance_m=distance_m, duration_s=duration_s)],
            engine=self.name,
            costing=costing,
        )


__all__ = ["COSTINGS", "DEFAULT_BASE_URL", "MAX_WAYPOINTS", "OpenRouteServiceAdapter"]
