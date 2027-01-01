"""不動産情報ライブラリ(www.reinfolib.mlit.go.jp)からのGISレイヤ自動取得。

`app/integrations/feed_registry/__init__.py` と同じ形にしている。
**未構成でも他の取り込み経路(Shapefileアップロード)はまったく影響を
受けない**(設計書 H-1 と同じ考え方)。
"""

from __future__ import annotations

from functools import lru_cache

from app.config import get_settings
from app.integrations.reinfolib.client import (
    DEFAULT_BASE_URL,
    ReinfolibClient,
    ReinfolibNotConfiguredError,
    ReinfolibUnavailableError,
)
from app.integrations.reinfolib.datasets import (
    PREFECTURE_BBOX,
    REINFOLIB_DATASET_SPECS,
    ReinfolibDatasetSpec,
    admin_code_prefecture,
    tiles_covering_bbox,
)


@lru_cache(maxsize=1)
def get_reinfolib_client() -> ReinfolibClient:
    settings = get_settings()
    if not settings.reinfolib_configured:
        raise ReinfolibNotConfiguredError()
    return ReinfolibClient(
        api_key=settings.reinfolib_api_key,
        base_url=settings.reinfolib_base_url,
        timeout=settings.reinfolib_timeout,
    )


def reset_reinfolib_client() -> None:
    """テストと設定変更のため。"""
    get_reinfolib_client.cache_clear()


__all__ = [
    "DEFAULT_BASE_URL",
    "PREFECTURE_BBOX",
    "REINFOLIB_DATASET_SPECS",
    "ReinfolibClient",
    "ReinfolibDatasetSpec",
    "ReinfolibNotConfiguredError",
    "ReinfolibUnavailableError",
    "admin_code_prefecture",
    "get_reinfolib_client",
    "reset_reinfolib_client",
    "tiles_covering_bbox",
]
