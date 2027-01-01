"""経路探索の抽象化（要件22 / 設計書 H-2）。

**エンジンに依存しない形を先に決める。** Valhalla / OSRM / 自前サービスの
どれでも差し替えられるようにし、未構成（`none`）でも手動 Shape 編集が
完全に動くことを型で保証する。

守っている境界:

  1. **読み取り専用。** Adapter は DB を触らない。保存は Shape 編集 API から
     明示的に行う（要件22 が「Preview → 保存」を求めている理由）
  2. **capabilities を返す。** 対応する costing や上限はエンジンごとに違う。
     画面がエンジン名で分岐しないよう、能力を宣言として返す
  3. **エンジンのエラー詳細を外へ出さない。** 内部 URL や生の応答は
     ログにのみ残す（要件39 / 設計書 I-5）
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from app.errors import AppError


class RoutingNotConfiguredError(AppError):
    """エンジンが未構成。手動編集は影響を受けない（設計書 H-1）。"""

    code = "ROUTING_NOT_CONFIGURED"
    http_status = 409
    message = "経路探索エンジンが構成されていません。手動での形状編集は利用できます。"


class RoutingEngineError(AppError):
    code = "ROUTING_ENGINE_ERROR"
    http_status = 502
    message = "経路探索エンジンでエラーが発生しました。"


class RoutingNoRouteError(AppError):
    code = "ROUTING_NO_ROUTE"
    http_status = 422
    message = "指定した地点を結ぶ経路が見つかりませんでした。"


class RoutingTooManyWaypointsError(AppError):
    code = "ROUTING_TOO_MANY_WAYPOINTS"
    http_status = 422
    message = "経由地が多すぎます。"


@dataclass(frozen=True, slots=True)
class Waypoint:
    lat: float
    lon: float
    # break = 必ず通過して区切る / via = 通過するが区切らない
    type: str = "break"


@dataclass(frozen=True, slots=True)
class Costing:
    value: str
    label: str


@dataclass(frozen=True, slots=True)
class Capabilities:
    """エンジンの能力（API 設計 7章）。

    `configured=False` のとき、フロントは経路生成 UI を無効表示する。
    **手動編集は無効化しない。**
    """

    engine: str
    configured: bool
    costings: tuple[Costing, ...] = ()
    default_costing: str | None = None
    supports_map_matching: bool = False
    supports_exclusions: bool = False
    max_waypoints: int = 0
    # 未構成の理由（利用者に見せる。内部 URL は含めない）
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "configured": self.configured,
            "costings": [{"value": item.value, "label": item.label} for item in self.costings],
            "default_costing": self.default_costing,
            "supports_map_matching": self.supports_map_matching,
            "supports_exclusions": self.supports_exclusions,
            "max_waypoints": self.max_waypoints,
            "reason": self.reason,
        }


@dataclass(slots=True)
class RouteLeg:
    distance_m: float
    duration_s: float


@dataclass(slots=True)
class RouteResult:
    """経路探索の結果。**保存に使う ID を一切含まない**（要件22）。"""

    # [経度, 緯度] の列（GeoJSON の順）
    coordinates: list[tuple[float, float]]
    distance_m: float
    duration_s: float
    legs: list[RouteLeg] = field(default_factory=list)
    engine: str = ""
    costing: str = ""
    warnings: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "geometry": {
                "type": "LineString",
                "coordinates": [[lon, lat] for lon, lat in self.coordinates],
            },
            "distance_m": round(self.distance_m, 1),
            "duration_s": round(self.duration_s, 1),
            "legs": [
                {"distance_m": round(leg.distance_m, 1), "duration_s": round(leg.duration_s, 1)}
                for leg in self.legs
            ],
            "point_count": len(self.coordinates),
            "engine": {"name": self.engine, "costing": self.costing},
            "warnings": self.warnings,
        }


class RoutingAdapter(ABC):
    """経路探索エンジンの共通インタフェース。"""

    name: str = "unknown"

    @abstractmethod
    def capabilities(self) -> Capabilities:
        """このエンジンの能力。接続確認まで行ってよい。"""

    @abstractmethod
    def route(
        self,
        waypoints: list[Waypoint],
        *,
        costing: str,
        exclude_locations: list[Waypoint] | None = None,
    ) -> RouteResult:
        """地点列を結ぶ経路を返す。**DB を触らない。**"""

    def match(self, points: list[Waypoint], *, costing: str) -> RouteResult:
        """マップマッチング。対応しないエンジンでは 409 を投げる。"""
        raise RoutingNotConfiguredError(
            "このエンジンはマップマッチングに対応していません。",
            details={"engine": self.name},
        )


__all__ = [
    "Capabilities",
    "Costing",
    "RouteLeg",
    "RouteResult",
    "RoutingAdapter",
    "RoutingEngineError",
    "RoutingNoRouteError",
    "RoutingNotConfiguredError",
    "RoutingTooManyWaypointsError",
    "Waypoint",
]
