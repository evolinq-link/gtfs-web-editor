"""GTFS データリポジトリの抽象化（API 設計 5-2 / 設計書 C 章）。

**取り込み経路を増やすが、取り込み本体は増やさない。** リポジトリから得るのは
最終的に ZIP の URL であり、そこから先は URL 取り込みと同じ道を通る。
ダウンロード・SSRF 再検証・展開・検証を二重に実装しない。

`RoutingAdapter` と同じ約束を置く。

  1. **読み取り専用。** Adapter は DB を触らない
  2. **`capabilities()` を返す。** 使えないとき（閉じたネットワーク、
     相手側の障害）は例外ではなく `available=False` と理由を返す。
     画面が「リポジトリは使えないがアップロードはできる」状態を描けるように
  3. **相手のエラー詳細を外へ出さない。** 内部 URL や生の応答はログにのみ残す
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.errors import AppError

# gtfs-data.jp の「GTFS ファイルを取得」API が受け付ける版指定（`rid`）。
# current = 現在有効、もしくは直近過去。prev_N = N 回前の版。
# next_N = N 回先の予告版。next = next_1、無ければ current。
FEED_RID_VALUES = (
    "prev_3",
    "prev_2",
    "prev_1",
    "current",
    "next_1",
    "next_2",
    "next_3",
    "next",
)
DEFAULT_FEED_RID = "current"


class FeedRegistryUnavailableError(AppError):
    """リポジトリへ到達できない。取り込み自体は他の経路で行える。"""

    code = "FEED_REGISTRY_UNAVAILABLE"
    http_status = 502
    message = "GTFS データリポジトリに接続できません。ZIP のアップロードは利用できます。"


class FeedRegistryNotConfiguredError(AppError):
    code = "FEED_REGISTRY_NOT_CONFIGURED"
    http_status = 409
    message = "リポジトリからの取り込みは無効化されています。"


class FeedNotFoundInRegistryError(AppError):
    code = "FEED_NOT_FOUND_IN_REGISTRY"
    http_status = 404
    message = "指定されたフィードがリポジトリに見つかりません。"


@dataclass(frozen=True, slots=True)
class RegistryFeed:
    """リポジトリの 1 フィード（= 1 事業者の 1 路線群の 1 版）。

    **`download_url` を持つのが要点。** ここから先は URL 取り込みと同じ。
    """

    # `{organization_id}/{feed_id}` を識別子にする（リポジトリ内で一意）
    organization_id: str
    organization_name: str
    feed_id: str
    feed_name: str
    download_url: str
    # 有効期間。**期限切れを既定で隠さない**（古い版を誤って取り込ませない）
    valid_from: date | None = None
    valid_to: date | None = None
    prefecture_id: int | None = None
    prefecture: str | None = None
    license_id: str | None = None
    license_url: str | None = None
    organization_web_url: str | None = None
    page_url: str | None = None
    last_updated_at: str | None = None
    published_at: str | None = None
    file_uid: str | None = None

    @property
    def key(self) -> str:
        return f"{self.organization_id}/{self.feed_id}"

    def is_expired(self, today: date) -> bool:
        return self.valid_to is not None and self.valid_to < today

    def to_dict(self, *, today: date) -> dict[str, Any]:
        return {
            "organization_id": self.organization_id,
            "organization_name": self.organization_name,
            "organization_web_url": self.organization_web_url,
            "feed_id": self.feed_id,
            "feed_name": self.feed_name,
            "key": self.key,
            "prefecture_id": self.prefecture_id,
            "prefecture": self.prefecture,
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "valid_to": self.valid_to.isoformat() if self.valid_to else None,
            "expired": self.is_expired(today),
            "license_id": self.license_id,
            "license_url": self.license_url,
            "page_url": self.page_url,
            "last_updated_at": self.last_updated_at,
            "published_at": self.published_at,
            # **ダウンロード URL は返さない。** 取り込みはサーバが解決した
            # URL で行う（画面から任意の URL を差し込ませない）
        }


@dataclass(frozen=True, slots=True)
class RegistryCapabilities:
    name: str
    label: str
    available: bool
    supports_search: bool = True
    supports_prefecture_filter: bool = True
    feed_count: int | None = None
    # 使えない理由（利用者に見せる。内部 URL は含めない）
    reason: str | None = None
    catalog_url: str | None = None
    terms_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "available": self.available,
            "supports_search": self.supports_search,
            "supports_prefecture_filter": self.supports_prefecture_filter,
            "feed_count": self.feed_count,
            "reason": self.reason,
            "catalog_url": self.catalog_url,
            "terms_url": self.terms_url,
        }


class FeedRegistryAdapter(ABC):
    """リポジトリの共通インタフェース。"""

    name: str = "unknown"
    label: str = "リポジトリ"

    @abstractmethod
    def capabilities(self) -> RegistryCapabilities:
        """使えるか。接続確認まで行ってよい。"""

    @abstractmethod
    def search(
        self,
        *,
        keyword: str | None = None,
        prefecture_id: int | None = None,
        include_expired: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RegistryFeed], int]:
        """検索結果と総件数。**DB を触らない。**"""

    @abstractmethod
    def get_feed(
        self, organization_id: str, feed_id: str, *, rid: str = DEFAULT_FEED_RID
    ) -> RegistryFeed:
        """1 件を取る。取り込み直前に URL を解決するために使う。

        `rid`（`FEED_RID_VALUES` のいずれか）で「現在」以外の版（過去 3 回・
        予告 3 回）も選べる。**`rid` 以外の場合、有効期間などのメタデータは
        「現在」の版のものであり、選んだ版とは一致しない**（カタログ検索が
        現在の版しか返さないため）。実装は誤解を招くメタデータを持ち帰らない。
        """


__all__ = [
    "DEFAULT_FEED_RID",
    "FEED_RID_VALUES",
    "FeedNotFoundInRegistryError",
    "FeedRegistryAdapter",
    "FeedRegistryNotConfiguredError",
    "FeedRegistryUnavailableError",
    "RegistryCapabilities",
    "RegistryFeed",
]
