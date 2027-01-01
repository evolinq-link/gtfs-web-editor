"""GTFS データリポジトリ（gtfs-data.jp）Adapter。

実 API を叩いて確認した契約（2026-08 時点）:

  GET https://api.gtfs-data.jp/v2/files
    → {"code": 200, "message": "...", "body": [ {...}, ... ]}
    認証は不要。**クエリパラメータは効かない**（`limit` や `pref_id` を付けても
    全件が返る）ので、**カタログ全件を取得してこちら側で絞り込む**。
    2026-08 時点で 548 フィード / 約 790KB。

  body[] の項目（実応答のまま）:
    organization_id / organization_name / organization_web_url / organization_email
    feed_id / feed_name / feed_pref_id / feed_license_id / feed_license_url
    feed_url / feed_page_url
    file_uid / file_rid / file_from_date / file_to_date
    file_url / file_stop_url / file_route_url / file_tracking_url
    file_last_updated_at / file_published_at

  `file_url` は S3 の署名付き URL へ 302 する。**署名には期限がある**ため、
  取り込み直前に取り直す（キャッシュした URL を使い回さない）。

`organization_email` は取り込みに不要な個人情報相当なので**保持しない**（要件39）。
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import date, datetime
from typing import Any

import httpx

from app.integrations.feed_registry.base import (
    DEFAULT_FEED_RID,
    FeedNotFoundInRegistryError,
    FeedRegistryAdapter,
    FeedRegistryUnavailableError,
    RegistryCapabilities,
    RegistryFeed,
)
from app.logging import get_logger

logger = get_logger(__name__)

DEFAULT_BASE_URL = "https://api.gtfs-data.jp/v2"
CATALOG_URL = "https://gtfs-data.jp/"
TERMS_URL = "https://gtfs-data.jp/terms"

# 取り込み直前にカタログを取り直す閾値（秒）。
# `file_url` は署名付き URL へ 302 するため、古い URL は失効している。
URL_FRESHNESS_S = 600.0

# 都道府県（JIS X 0401）。`feed_pref_id` は 1..47。
# 画面に「北海道」と出すために持つ。**API はコードしか返さない。**
PREFECTURES: dict[int, str] = {
    1: "北海道",
    2: "青森県",
    3: "岩手県",
    4: "宮城県",
    5: "秋田県",
    6: "山形県",
    7: "福島県",
    8: "茨城県",
    9: "栃木県",
    10: "群馬県",
    11: "埼玉県",
    12: "千葉県",
    13: "東京都",
    14: "神奈川県",
    15: "新潟県",
    16: "富山県",
    17: "石川県",
    18: "福井県",
    19: "山梨県",
    20: "長野県",
    21: "岐阜県",
    22: "静岡県",
    23: "愛知県",
    24: "三重県",
    25: "滋賀県",
    26: "京都府",
    27: "大阪府",
    28: "兵庫県",
    29: "奈良県",
    30: "和歌山県",
    31: "鳥取県",
    32: "島根県",
    33: "岡山県",
    34: "広島県",
    35: "山口県",
    36: "徳島県",
    37: "香川県",
    38: "愛媛県",
    39: "高知県",
    40: "福岡県",
    41: "佐賀県",
    42: "長崎県",
    43: "熊本県",
    44: "大分県",
    45: "宮崎県",
    46: "鹿児島県",
    47: "沖縄県",
}


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


class GtfsDataJpAdapter(FeedRegistryAdapter):
    name = "gtfs_data_jp"
    label = "GTFS データリポジトリ（gtfs-data.jp）"

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        cache_ttl: float = 3600.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._cache_ttl = cache_ttl
        self._cache: list[RegistryFeed] | None = None
        self._cached_at = 0.0

    # -------------------------------------------------------------------------
    # カタログの取得
    # -------------------------------------------------------------------------
    def _fetch_catalog(self) -> list[RegistryFeed]:
        """全件を取得して解析する。**クエリで絞れないため全件取る。**"""
        try:
            response = httpx.get(
                f"{self._base_url}/files",
                timeout=self._timeout,
                # 約 790KB。gzip が効くので必ず受け入れる
                headers={"Accept-Encoding": "gzip"},
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "feed registry unreachable",
                extra={"extra_fields": {"registry": self.name, "error": type(exc).__name__}},
            )
            raise FeedRegistryUnavailableError() from exc

        if response.status_code >= 400:
            logger.warning(
                "feed registry error",
                extra={"extra_fields": {"registry": self.name, "status": response.status_code}},
            )
            raise FeedRegistryUnavailableError()

        try:
            payload = response.json()
        except ValueError as exc:
            raise FeedRegistryUnavailableError("リポジトリの応答を解釈できませんでした。") from exc

        body = payload.get("body") if isinstance(payload, dict) else None
        if not isinstance(body, list):
            raise FeedRegistryUnavailableError("リポジトリの応答形式が想定と異なります。")

        feeds: list[RegistryFeed] = []
        for item in body:
            if not isinstance(item, dict):
                continue
            organization_id = _text(item.get("organization_id"))
            feed_id = _text(item.get("feed_id"))
            download_url = _text(item.get("file_url"))
            # この 3 つが無いものは取り込めないので載せない
            if organization_id is None or feed_id is None or download_url is None:
                continue

            prefecture_id = item.get("feed_pref_id")
            prefecture_id = prefecture_id if isinstance(prefecture_id, int) else None

            feeds.append(
                RegistryFeed(
                    organization_id=organization_id,
                    organization_name=_text(item.get("organization_name")) or organization_id,
                    feed_id=feed_id,
                    feed_name=_text(item.get("feed_name")) or feed_id,
                    download_url=download_url,
                    valid_from=_parse_date(item.get("file_from_date")),
                    valid_to=_parse_date(item.get("file_to_date")),
                    prefecture_id=prefecture_id,
                    prefecture=PREFECTURES.get(prefecture_id) if prefecture_id else None,
                    license_id=_text(item.get("feed_license_id")),
                    license_url=_text(item.get("feed_license_url")),
                    organization_web_url=_text(item.get("organization_web_url")),
                    page_url=_text(item.get("feed_page_url")),
                    last_updated_at=_text(item.get("file_last_updated_at")),
                    published_at=_text(item.get("file_published_at")),
                    file_uid=_text(item.get("file_uid")),
                )
            )

        logger.info(
            "feed registry catalog loaded",
            extra={"extra_fields": {"registry": self.name, "feeds": len(feeds)}},
        )
        return feeds

    def _catalog(self, *, force: bool = False) -> list[RegistryFeed]:
        """キャッシュ付きのカタログ。

        **1 検索ごとに 790KB を取りに行かない。** 相手のサービスへの負荷でも
        あるので、既定 1 時間はキャッシュする。
        """
        now = time.monotonic()
        if not force and self._cache is not None and now - self._cached_at < self._cache_ttl:
            return self._cache

        feeds = self._fetch_catalog()
        self._cache = feeds
        self._cached_at = now
        return feeds

    def invalidate(self) -> None:
        self._cache = None
        self._cached_at = 0.0

    # -------------------------------------------------------------------------
    # FeedRegistryAdapter
    # -------------------------------------------------------------------------
    def capabilities(self) -> RegistryCapabilities:
        """到達できないときも例外にしない（画面が状態を描けるようにする）。"""
        try:
            feeds = self._catalog()
        except FeedRegistryUnavailableError as exc:
            return RegistryCapabilities(
                name=self.name,
                label=self.label,
                available=False,
                reason=exc.message,
                catalog_url=CATALOG_URL,
                terms_url=TERMS_URL,
            )

        return RegistryCapabilities(
            name=self.name,
            label=self.label,
            available=True,
            feed_count=len(feeds),
            catalog_url=CATALOG_URL,
            terms_url=TERMS_URL,
        )

    def search(
        self,
        *,
        keyword: str | None = None,
        prefecture_id: int | None = None,
        include_expired: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RegistryFeed], int]:
        """事業者名・フィード名・ID を対象に絞り込む。

        **相手の API が絞り込みに対応しないため、こちらで行う**（この
        モジュールの冒頭に書いた通り、クエリパラメータは無視される）。
        """
        feeds = self._catalog()
        today = date.today()

        if not include_expired:
            # 期限切れの版を既定で出さない。古い版を誤って取り込ませないため
            feeds = [feed for feed in feeds if not feed.is_expired(today)]

        if prefecture_id is not None:
            feeds = [feed for feed in feeds if feed.prefecture_id == prefecture_id]

        if keyword:
            needle = keyword.strip().casefold()
            feeds = [
                feed
                for feed in feeds
                if needle in feed.organization_name.casefold()
                or needle in feed.feed_name.casefold()
                or needle in feed.organization_id.casefold()
                or needle in feed.feed_id.casefold()
                or (feed.prefecture is not None and needle in feed.prefecture.casefold())
            ]

        feeds = sorted(feeds, key=lambda feed: (feed.prefecture_id or 99, feed.organization_name))
        total = len(feeds)
        return feeds[offset : offset + limit], total

    def get_feed(
        self, organization_id: str, feed_id: str, *, rid: str = DEFAULT_FEED_RID
    ) -> RegistryFeed:
        """取り込み直前の 1 件取得。

        **キャッシュした署名付き URL を使い回さない。** `file_url` は S3 の
        署名付き URL へ 302 し、署名には期限がある。古いキャッシュから返すと
        「検索はできるのに取り込みだけ失敗する」ことになる。

        **カタログ検索（`/v2/files`）は「現在」の版しか返さない。**
        `rid` で過去・予告の版を選ぶときは、フィード取得 API
        （`/v2/organizations/{org}/feeds/{feed}/files/feed.zip?rid=...`）へ
        直接組み立てて差し替える。組織・フィードが実在することの確認には
        カタログ検索を使うが、`current` 以外では**有効期間などのメタデータを
        持ち帰らない**（それらはカタログの「現在」の値であり、選んだ版の
        値ではないため、誤解を招く）。
        """
        stale = self._cache is None or time.monotonic() - self._cached_at > URL_FRESHNESS_S
        found = self._find(self._catalog(force=stale), organization_id, feed_id)

        if found is None and not stale:
            # 直前に追加されたフィードの可能性がある。1 度だけ取り直す
            found = self._find(self._catalog(force=True), organization_id, feed_id)

        if found is None:
            raise FeedNotFoundInRegistryError(
                "指定されたフィードがリポジトリに見つかりません。",
                details={"organization_id": organization_id, "feed_id": feed_id},
            )

        if rid == DEFAULT_FEED_RID:
            return found

        return replace(
            found,
            download_url=(
                f"{self._base_url}/organizations/{organization_id}/feeds/{feed_id}"
                f"/files/feed.zip?rid={rid}"
            ),
            valid_from=None,
            valid_to=None,
            last_updated_at=None,
            published_at=None,
            file_uid=None,
        )

    @staticmethod
    def _find(feeds: list[RegistryFeed], organization_id: str, feed_id: str) -> RegistryFeed | None:
        for feed in feeds:
            if feed.organization_id == organization_id and feed.feed_id == feed_id:
                return feed
        return None


def parse_registry_datetime(value: str | None) -> datetime | None:
    """`file_last_updated_at` を日時にする。表示の並び替えに使う。"""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


__all__ = [
    "CATALOG_URL",
    "DEFAULT_BASE_URL",
    "PREFECTURES",
    "TERMS_URL",
    "URL_FRESHNESS_S",
    "GtfsDataJpAdapter",
    "parse_registry_datetime",
]
