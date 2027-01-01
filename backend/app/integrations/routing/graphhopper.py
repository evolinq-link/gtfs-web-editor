"""GraphHopper 経路探索（ホスト型 API / 設計書 C-5）。

**Valhalla と違い、自前でタイルを構築しない。** GraphHopper Directions API は
世界中の道路データをあらかじめ構築済みのホスト型 API であり、呼び出す側は
API キーを 1 つ持てばよい（要件21・22）。OSM 抽出データのダウンロードや
タイル生成が要らない分、次の 2 点を引き受ける。

  1. **通信が必要。** 自前ホストの Valhalla と違い、オフラインでは使えない
  2. **座標を外部（GraphHopper 社）へ送る。** 停留所・形状の緯度経度が
     渡ることになるため、使うかどうかは運用側の判断に委ねる（設計書 I-5）

マップマッチング（`match`）は実装しない。ホスト型 API では提供されていない
（自前ホストの GraphHopper でのみ使える機能）ため、基底クラスの既定どおり
「対応していない」（409）を返す。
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

# 公開 API の既定 URL。自前ホストの GraphHopper に差し替えたい場合は
# `routing_base_url` で上書きする（設定は `config.py` 参照）
DEFAULT_BASE_URL = "https://graphhopper.com/api/1"

# 未検証の保守的な上限（Valhalla と同じ値）。超えると GraphHopper 側が断る
MAX_WAYPOINTS = 50

COSTINGS = (
    Costing("bus", "バス"),
    Costing("car", "自動車"),
    Costing("foot", "徒歩"),
    Costing("bike", "自転車"),
)


class GraphHopperAdapter(RoutingAdapter):
    name = "graphhopper"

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
        """**接続確認はしない。** ホスト型 API は「鍵があるか」だけで判断する。

        Valhalla（自前ホスト）は毎回の接続確認に意味がある（動いていないことが
        普通に起こる）が、ホスト型 API を毎回叩くと無料枠のクレジットを
        画面を開くだけで消費してしまう。鍵が間違っていた場合は `route()` の
        呼び出し時にエラーとして分かる。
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
        # GraphHopper に「通過するだけ」（via）の区別は無いため、全地点を
        # 経由地として渡す（除外地点の指定にも対応しない）
        del exclude_locations

        payload: dict[str, Any] = {
            "points": [[point.lon, point.lat] for point in waypoints],
            "profile": costing,
            "points_encoded": False,
            "instructions": False,
        }

        try:
            response = httpx.post(
                f"{self._base_url}/route",
                params={"key": self._api_key},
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
            # **鍵の中身はログに残さない。** 状態だけ記録する（要件39）
            logger.warning(
                "routing engine auth failed",
                extra={"extra_fields": {"engine": self.name, "status": response.status_code}},
            )
            raise RoutingEngineError(
                "経路探索エンジンの認証に失敗しました（API キーを確認してください）。"
            )
        if response.status_code == 400:
            # **GraphHopper は「経路なし」と「不正なパラメータ」の両方を 400 で
            # 返す。**「アカウントでは car|bike|foot しか使えず bus は不可」の
            # ような、利用者には分からない理由もここに含まれる。応答本文には
            # 鍵が含まれないので、理由を診断できるようログにだけ残す
            # （利用者には出さない — 要件39 / エンジンのエラー詳細を外へ出さない）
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
        paths = body.get("paths") if isinstance(body, dict) else None
        if not isinstance(paths, list) or not paths:
            raise RoutingEngineError("経路探索の応答を解釈できませんでした。")

        path = paths[0]
        points = path.get("points") if isinstance(path, dict) else None
        coordinates_raw = points.get("coordinates") if isinstance(points, dict) else None
        if not isinstance(coordinates_raw, list):
            raise RoutingEngineError("経路探索の応答を解釈できませんでした。")

        coordinates = [(float(lon), float(lat)) for lon, lat in coordinates_raw]
        distance_m = float(path.get("distance", 0.0))
        # GraphHopper の time はミリ秒
        duration_s = float(path.get("time", 0.0)) / 1000.0

        return RouteResult(
            coordinates=coordinates,
            distance_m=distance_m,
            duration_s=duration_s,
            legs=[RouteLeg(distance_m=distance_m, duration_s=duration_s)],
            engine=self.name,
            costing=costing,
        )


__all__ = ["COSTINGS", "DEFAULT_BASE_URL", "MAX_WAYPOINTS", "GraphHopperAdapter"]
