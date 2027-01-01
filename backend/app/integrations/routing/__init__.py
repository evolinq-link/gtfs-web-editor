"""経路探索エンジンの選択（設計書 C-5 / H-1 / Q12）。

**未構成が正常な状態**である。経路探索は任意機能で、`routing.engine=none`
でも手動 Shape 編集はすべて動く。エンジン名で画面が分岐しないよう、
能力は `capabilities()` が宣言として返す。
"""

from __future__ import annotations

from typing import Any

from app.config import get_settings
from app.integrations.routing.base import (
    Capabilities,
    Costing,
    RouteLeg,
    RouteResult,
    RoutingAdapter,
    RoutingEngineError,
    RoutingNoRouteError,
    RoutingNotConfiguredError,
    RoutingTooManyWaypointsError,
    Waypoint,
)
from app.integrations.routing.fake import FakeRoutingAdapter
from app.integrations.routing.graphhopper import GraphHopperAdapter

# Valhalla / OpenRouteService の Adapter 実装自体は残す（将来の再有効化に
# 備えて）が、`get_routing_adapter()` からは使わない。対応エンジンは
# graphhopper のみ（`config.py::RoutingEngine` 参照）。
from app.integrations.routing.openrouteservice import OpenRouteServiceAdapter
from app.integrations.routing.valhalla import ValhallaAdapter

_DEFAULT_NOT_CONFIGURED_REASON = (
    "経路探索エンジンは構成されていません（ROUTING_ENGINE で設定します）。"
)


class NullRoutingAdapter(RoutingAdapter):
    """未構成のエンジン。

    `None` を返す設計にしないのは、呼び出し側に `if adapter is None` を
    散らせないためである。**能力を «無い» と宣言するオブジェクト**を返す。

    理由は呼び出し側で差し替えられる。「システムとして経路探索が無効」と
    「この利用者が GraphHopper の API キーを未登録」は別の理由なので、
    利用者に見せるメッセージを区別する。
    """

    name = "none"

    def __init__(self, *, reason: str = _DEFAULT_NOT_CONFIGURED_REASON) -> None:
        self._reason = reason

    def capabilities(self) -> Capabilities:
        return Capabilities(engine=self.name, configured=False, reason=self._reason)

    def route(
        self,
        waypoints: list[Waypoint],
        *,
        costing: str,
        exclude_locations: list[Waypoint] | None = None,
    ) -> RouteResult:
        raise RoutingNotConfiguredError(self._reason)


def get_routing_adapter(user_api_key: str | None = None) -> RoutingAdapter:
    """設定と、その利用者の API キーに応じた Adapter。

    **プロセス内でキャッシュしない。** GraphHopper の API キーは利用者ごとの
    設定になったため、呼び出しごとに変わりうる（以前の `functools.lru_cache`
    は「設定は起動時に決まって変わらない」前提で、単一の Adapter を使い
    回すためのものだった）。Adapter の生成自体は通信を伴わず軽い。
    """
    settings = get_settings()
    engine = settings.routing_engine

    if engine == "graphhopper":
        if not user_api_key:
            return NullRoutingAdapter(
                reason="GraphHopper の API キーが未設定です。アカウント設定から登録してください。"
            )
        gh_kwargs: dict[str, Any] = {
            "timeout": float(settings.routing_timeout),
            "costing": settings.routing_costing,
        }
        if settings.routing_base_url:
            gh_kwargs["base_url"] = settings.routing_base_url
        return GraphHopperAdapter(user_api_key, **gh_kwargs)
    if engine == "fake":
        return FakeRoutingAdapter()

    return NullRoutingAdapter()


def reset_routing_adapter() -> None:
    """互換のために残す no-op。

    `get_routing_adapter()` はもうキャッシュしない（利用者ごとに戻り値が
    変わるため）ので、呼んでも何もしない。既存テストの
    `monkeypatch.setenv(...) → get_settings.cache_clear() →
    reset_routing_adapter()` という並びを書き換えずに済むよう残している。
    """


__all__ = [
    "Capabilities",
    "Costing",
    "FakeRoutingAdapter",
    "GraphHopperAdapter",
    "NullRoutingAdapter",
    "OpenRouteServiceAdapter",
    "RouteLeg",
    "RouteResult",
    "RoutingAdapter",
    "RoutingEngineError",
    "RoutingNoRouteError",
    "RoutingNotConfiguredError",
    "RoutingTooManyWaypointsError",
    "ValhallaAdapter",
    "Waypoint",
    "get_routing_adapter",
    "reset_routing_adapter",
]
