"""経路探索のスキーマ（API 設計 7章）。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class WaypointInput(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    type: str = Field(
        default="break",
        description="break=区切る / via=通過のみ",
        pattern="^(break|via|through)$",
    )


class RouteRequest(BaseModel):
    waypoints: list[WaypointInput] = Field(min_length=2)
    costing: str = Field(default="bus", max_length=32)
    exclude_locations: list[WaypointInput] = Field(default_factory=list)
    simplify_tolerance_m: float | None = Field(
        default=None,
        ge=0,
        le=100,
        description="点列の簡略化。null なら簡略化しない（保存前に減らせる）",
    )


class MatchRequest(BaseModel):
    points: list[WaypointInput] = Field(min_length=2)
    costing: str = Field(default="bus", max_length=32)
    simplify_tolerance_m: float | None = Field(default=None, ge=0, le=100)


class ShapeCandidateRequest(BaseModel):
    mode: str = Field(
        default="route",
        pattern="^(route|straight_line)$",
        description=(
            "route（既定）= 経路探索エンジンで生成（要設定） / "
            "straight_line = 停留所を直線で結ぶだけ（エンジン不要・常に使える）"
        ),
    )
    costing: str = Field(default="bus", max_length=32)
    from_stop_sequence: int | None = Field(
        default=None, description="この停車順から。省略すると先頭"
    )
    to_stop_sequence: int | None = Field(default=None, description="この停車順まで。省略すると末尾")
    simplify_tolerance_m: float | None = Field(default=None, ge=0, le=100)


class CostingRead(BaseModel):
    value: str
    label: str


class CapabilitiesResponse(BaseModel):
    engine: str
    configured: bool = Field(
        description="false なら経路生成 UI を無効表示する。手動編集は無効化しない"
    )
    costings: list[CostingRead] = Field(default_factory=list)
    default_costing: str | None = None
    supports_map_matching: bool = False
    supports_exclusions: bool = False
    max_waypoints: int = 0
    reason: str | None = Field(default=None, description="未構成の理由（利用者向け）")


__all__ = [
    "CapabilitiesResponse",
    "CostingRead",
    "MatchRequest",
    "RouteRequest",
    "ShapeCandidateRequest",
    "WaypointInput",
]
