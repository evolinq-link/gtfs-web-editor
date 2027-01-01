"""GTFS データリポジトリ Adapter の選択（設計書 C 章 / API 設計 5-2）。

`routing` と同じ形にしている。**未構成・到達不能でも他の取り込み経路は
まったく影響を受けない**（設計書 H-1 と同じ考え方）。

閉じたネットワークでは `FEED_REGISTRY_ENABLED=false` にして無効化する。
"""

from __future__ import annotations

from functools import lru_cache

from app.config import get_settings
from app.integrations.feed_registry.base import (
    DEFAULT_FEED_RID,
    FEED_RID_VALUES,
    FeedNotFoundInRegistryError,
    FeedRegistryAdapter,
    FeedRegistryNotConfiguredError,
    FeedRegistryUnavailableError,
    RegistryCapabilities,
    RegistryFeed,
)
from app.integrations.feed_registry.gtfs_data_jp import (
    CATALOG_URL,
    PREFECTURES,
    TERMS_URL,
    GtfsDataJpAdapter,
)


@lru_cache(maxsize=1)
def get_feed_registries() -> tuple[FeedRegistryAdapter, ...]:
    """有効なリポジトリの一覧。

    **Adapter のインスタンスを共有する。** カタログをメモリにキャッシュする
    ため、毎回作り直すと 1 検索ごとに 790KB を取りに行くことになる。
    """
    settings = get_settings()
    if not settings.feed_registry_enabled:
        return ()

    return (
        GtfsDataJpAdapter(
            base_url=settings.feed_registry_base_url,
            timeout=settings.feed_registry_timeout,
            cache_ttl=settings.feed_registry_cache_ttl,
        ),
    )


def get_feed_registry(name: str) -> FeedRegistryAdapter:
    """名前で 1 つ選ぶ。無効化されているときは 409。"""
    registries = get_feed_registries()
    if not registries:
        raise FeedRegistryNotConfiguredError()

    for registry in registries:
        if registry.name == name:
            return registry

    raise FeedNotFoundInRegistryError(
        f"リポジトリ '{name}' は利用できません。",
        details={"available": [item.name for item in registries]},
    )


def reset_feed_registries() -> None:
    """テストと設定変更のため。"""
    get_feed_registries.cache_clear()


__all__ = [
    "CATALOG_URL",
    "DEFAULT_FEED_RID",
    "FEED_RID_VALUES",
    "PREFECTURES",
    "TERMS_URL",
    "FeedNotFoundInRegistryError",
    "FeedRegistryAdapter",
    "FeedRegistryNotConfiguredError",
    "FeedRegistryUnavailableError",
    "GtfsDataJpAdapter",
    "RegistryCapabilities",
    "RegistryFeed",
    "get_feed_registries",
    "get_feed_registry",
    "reset_feed_registries",
]
