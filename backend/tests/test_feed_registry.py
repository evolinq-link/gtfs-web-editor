"""GTFS データリポジトリ Adapter のテスト（API 設計 5-2）。

**外部サービスへ出ない。** 実 API の応答を写したフィクスチャを使う
（フィールド名は 2026-08 に `https://api.gtfs-data.jp/v2/files` を叩いて
確認した実物と同じ）。相手のサービスが落ちていてもテストは通るべきである。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import httpx
import pytest

from app.errors import AppError
from app.integrations.feed_registry import (
    FeedNotFoundInRegistryError,
    FeedRegistryUnavailableError,
    GtfsDataJpAdapter,
    get_feed_registries,
    get_feed_registry,
    reset_feed_registries,
)

# 「まだ有効」な版だと分かればよいので、実行時点から十分先の日付を使う
# （絶対日付を書くと、実行日がそれを過ぎた瞬間にテストが時限爆弾になる）。
_STILL_VALID_TO_DATE = (date.today() + timedelta(days=365)).isoformat()

# 実応答から 3 件ぶんを写したもの（不要な個人情報は落とした）
CATALOG: dict[str, Any] = {
    "code": 200,
    "message": "OK",
    "body": [
        {
            "organization_id": "gan-wu",
            "organization_name": "岩宇地域公共交通活性化協議会",
            "organization_web_url": "https://www.town.kyowa.hokkaido.jp/life/?category=18",
            "feed_id": "shiokazeline",
            "feed_name": "しおかぜライン",
            "feed_pref_id": 1,
            "feed_license_id": "CC BY 4.0",
            "feed_license_url": "https://creativecommons.org/licenses/by/4.0/deed.ja",
            "feed_page_url": "https://gtfs-data.jp/search?target_feed=gan-wu*shiokazeline",
            "file_uid": "7624680b-fb7d-4509-a366-fb473f176b88",
            "file_from_date": "2025-10-01",
            "file_to_date": _STILL_VALID_TO_DATE,
            "file_url": (
                "https://api.gtfs-data.jp/v2/organizations/gan-wu/feeds/shiokazeline"
                "/files/feed.zip?uid=7624680b-fb7d-4509-a366-fb473f176b88"
            ),
            "file_last_updated_at": "2025-09-22T14:01:07.346408+09:00",
            "file_published_at": "2025-09-22T14:01:56.538328+09:00",
        },
        {
            "organization_id": "toyamachitetsu",
            "organization_name": "富山地方鉄道",
            "feed_id": "bus",
            "feed_name": "路線バス",
            "feed_pref_id": 16,
            "feed_license_id": "CC BY 4.0",
            "file_uid": "aaaaaaaa-0000-0000-0000-000000000001",
            "file_from_date": "2026-04-01",
            "file_to_date": _STILL_VALID_TO_DATE,
            "file_url": (
                "https://api.gtfs-data.jp/v2/organizations/toyamachitetsu/feeds/bus"
                "/files/feed.zip?uid=aaaaaaaa-0000-0000-0000-000000000001"
            ),
            "file_last_updated_at": "2026-03-25T10:00:00+09:00",
        },
        {
            # **期限切れ**の版。既定では検索結果に出さない
            "organization_id": "oldbus",
            "organization_name": "旧ダイヤ交通",
            "feed_id": "legacy",
            "feed_name": "旧ダイヤ",
            "feed_pref_id": 13,
            "file_uid": "bbbbbbbb-0000-0000-0000-000000000002",
            "file_from_date": "2019-04-01",
            "file_to_date": "2020-03-31",
            "file_url": (
                "https://api.gtfs-data.jp/v2/organizations/oldbus/feeds/legacy"
                "/files/feed.zip?uid=bbbbbbbb-0000-0000-0000-000000000002"
            ),
        },
        {
            # file_url が無い項目は取り込めないので載せない
            "organization_id": "broken",
            "organization_name": "壊れた事業者",
            "feed_id": "nofile",
            "feed_name": "ファイルなし",
            "feed_pref_id": 27,
        },
    ],
}


def stub_transport(
    payload: Any = CATALOG, *, status_code: int = 200, calls: list[str] | None = None
) -> Any:
    """`httpx.get` を差し替えるための偽応答。"""

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        if calls is not None:
            calls.append(url)
        content = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
        return httpx.Response(
            status_code,
            content=content,
            headers={"Content-Type": "application/json"},
            request=httpx.Request("GET", url),
        )

    return fake_get


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch) -> GtfsDataJpAdapter:
    monkeypatch.setattr(httpx, "get", stub_transport())
    return GtfsDataJpAdapter()


# =============================================================================
# カタログの解析
# =============================================================================
def test_capabilities_reports_feed_count(adapter: GtfsDataJpAdapter) -> None:
    capabilities = adapter.capabilities()

    assert capabilities.name == "gtfs_data_jp"
    assert capabilities.available is True
    # file_url を持たない 1 件は数に入らない
    assert capabilities.feed_count == 3
    assert capabilities.catalog_url


def test_unreachable_registry_is_reported_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    """**到達不能は正常な状態として返す。** 画面が説明できるようにする。"""

    def boom(url: str, **kwargs: Any) -> httpx.Response:
        raise httpx.ConnectError("no route", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", boom)
    capabilities = GtfsDataJpAdapter().capabilities()

    assert capabilities.available is False
    assert capabilities.reason
    # アップロードは使えることが読めるメッセージであること
    assert "アップロード" in capabilities.reason


def test_search_raises_when_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(url: str, **kwargs: Any) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", boom)

    with pytest.raises(FeedRegistryUnavailableError) as exc_info:
        GtfsDataJpAdapter().search()

    assert exc_info.value.http_status == 502


def test_error_status_is_translated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", stub_transport({"message": "Not Found"}, status_code=404))

    with pytest.raises(FeedRegistryUnavailableError):
        GtfsDataJpAdapter().search()


def test_unexpected_shape_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """相手の形式が変わったら黙って空にせず失敗させる。"""
    monkeypatch.setattr(httpx, "get", stub_transport({"code": 200, "body": "???"}))

    with pytest.raises(FeedRegistryUnavailableError):
        GtfsDataJpAdapter().search()


def test_prefecture_code_is_resolved_to_name(adapter: GtfsDataJpAdapter) -> None:
    """**API は都道府県コードしか返さない。** 名前はこちらで補う。"""
    feeds, _ = adapter.search(keyword="富山地方鉄道")

    assert len(feeds) == 1
    assert feeds[0].prefecture_id == 16
    assert feeds[0].prefecture == "富山県"


# =============================================================================
# 検索（相手の API が絞り込みに対応しないため自前で行う）
# =============================================================================
def test_expired_feeds_are_hidden_by_default(adapter: GtfsDataJpAdapter) -> None:
    """**古い版を誤って取り込ませない。**"""
    feeds, total = adapter.search()

    keys = {feed.key for feed in feeds}
    assert "oldbus/legacy" not in keys
    assert total == 2


def test_expired_feeds_can_be_included(adapter: GtfsDataJpAdapter) -> None:
    feeds, total = adapter.search(include_expired=True)

    assert total == 3
    expired = next(feed for feed in feeds if feed.key == "oldbus/legacy")
    assert expired.is_expired(date.today()) is True
    assert expired.to_dict(today=date.today())["expired"] is True


def test_search_matches_organization_and_feed_and_prefecture(
    adapter: GtfsDataJpAdapter,
) -> None:
    assert adapter.search(keyword="しおかぜ")[1] == 1
    assert adapter.search(keyword="toyamachitetsu")[1] == 1
    assert adapter.search(keyword="富山県")[1] == 1
    assert adapter.search(keyword="存在しない事業者")[1] == 0


def test_prefecture_filter(adapter: GtfsDataJpAdapter) -> None:
    feeds, total = adapter.search(prefecture_id=1)

    assert total == 1
    assert feeds[0].organization_id == "gan-wu"


def test_pagination(adapter: GtfsDataJpAdapter) -> None:
    first, total = adapter.search(limit=1, offset=0)
    second, _ = adapter.search(limit=1, offset=1)

    assert total == 2
    assert len(first) == 1
    assert first[0].key != second[0].key


def test_response_does_not_leak_download_url(adapter: GtfsDataJpAdapter) -> None:
    """**画面へ URL を返さない。** 取り込みはサーバが解決した URL で行う。"""
    feeds, _ = adapter.search()

    payload = feeds[0].to_dict(today=date.today())
    assert "download_url" not in payload
    assert "feed.zip" not in json.dumps(payload)


def test_catalog_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    """**1 検索ごとに 790KB を取りに行かない。**"""
    calls: list[str] = []
    monkeypatch.setattr(httpx, "get", stub_transport(calls=calls))
    adapter = GtfsDataJpAdapter()

    adapter.search()
    adapter.search(keyword="富山")
    adapter.capabilities()

    assert len(calls) == 1

    adapter.invalidate()
    adapter.search()
    assert len(calls) == 2


# =============================================================================
# 1 件取得（取り込み直前）
# =============================================================================
def test_get_feed_returns_download_url(adapter: GtfsDataJpAdapter) -> None:
    feed = adapter.get_feed("toyamachitetsu", "bus")

    assert feed.feed_name == "路線バス"
    assert feed.download_url.startswith("https://api.gtfs-data.jp/v2/organizations/")


def test_get_feed_refetches_when_cache_is_old(monkeypatch: pytest.MonkeyPatch) -> None:
    """**署名付き URL を使い回さない。** 古いキャッシュからは返さない。"""
    calls: list[str] = []
    monkeypatch.setattr(httpx, "get", stub_transport(calls=calls))
    adapter = GtfsDataJpAdapter()
    adapter.search()
    assert len(calls) == 1

    # 取得時刻を 20 分前に見せる（URL_FRESHNESS_S = 600 秒）
    monkeypatch.setattr(adapter, "_cached_at", adapter._cached_at - 1_200)
    adapter.get_feed("toyamachitetsu", "bus")

    assert len(calls) == 2


def test_get_feed_unknown_is_404(adapter: GtfsDataJpAdapter) -> None:
    with pytest.raises(FeedNotFoundInRegistryError) as exc_info:
        adapter.get_feed("nope", "nope")

    assert exc_info.value.http_status == 404


def test_feed_without_file_url_is_skipped(adapter: GtfsDataJpAdapter) -> None:
    """取り込めない項目は一覧に出さない（押しても失敗するボタンを作らない）。"""
    with pytest.raises(FeedNotFoundInRegistryError):
        adapter.get_feed("broken", "nofile")


# =============================================================================
# Adapter の選択（設定）
# =============================================================================
def test_registry_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """閉じたネットワークでは無効化できる。**他の取り込み経路は無傷。**"""
    monkeypatch.setenv("FEED_REGISTRY_ENABLED", "false")
    from app.config import get_settings

    get_settings.cache_clear()
    reset_feed_registries()

    assert get_feed_registries() == ()
    with pytest.raises(AppError) as exc_info:
        get_feed_registry("gtfs_data_jp")
    assert exc_info.value.code == "FEED_REGISTRY_NOT_CONFIGURED"

    get_settings.cache_clear()
    reset_feed_registries()


def test_registry_is_enabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FEED_REGISTRY_ENABLED", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()
    reset_feed_registries()

    registries = get_feed_registries()
    assert [item.name for item in registries] == ["gtfs_data_jp"]
    # インスタンスを共有する（カタログのキャッシュを効かせるため）
    assert get_feed_registries() is registries

    get_settings.cache_clear()
    reset_feed_registries()


def test_unknown_registry_name_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FEED_REGISTRY_ENABLED", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()
    reset_feed_registries()

    with pytest.raises(FeedNotFoundInRegistryError):
        get_feed_registry("mobility_database")

    get_settings.cache_clear()
    reset_feed_registries()
