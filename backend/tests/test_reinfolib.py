"""不動産情報ライブラリ連携のテスト(タイル計算・Client・設定)。

**外部サービスへ出ない。** `httpx.get` を差し替えて検証する
(`tests/test_feed_registry.py` と同じ型)。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.config import get_settings
from app.integrations.reinfolib import (
    ReinfolibNotConfiguredError,
    get_reinfolib_client,
    reset_reinfolib_client,
)
from app.integrations.reinfolib.client import ReinfolibClient, ReinfolibUnavailableError
from app.integrations.reinfolib.datasets import (
    PREFECTURE_BBOX,
    REINFOLIB_DATASET_SPECS,
    admin_code_prefecture,
    lonlat_to_tile,
    tiles_covering_bbox,
)
from app.services.geo_service import BBox


def stub_transport(payload: Any, *, status_code: int = 200, calls: list[str] | None = None) -> Any:
    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        if calls is not None:
            calls.append(url)
        content = json.dumps(payload).encode()
        return httpx.Response(
            status_code,
            content=content,
            headers={"Content-Type": "application/json"},
            request=httpx.Request("GET", url),
        )

    return fake_get


FEATURE_COLLECTION = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [137.2, 36.7]},
            "properties": {"P29_004_ja": "テスト小学校"},
        }
    ],
}


# =============================================================================
# タイル計算(純粋関数)
# =============================================================================
def test_lonlat_to_tile_origin_at_prime_meridian_equator() -> None:
    """赤道×本初子午線(0, 0)は、lat=0の場合 tan+sec=1 で ln(1)=0 になるため、

    手計算で正確に検証できる基準点である。z=1(世界を2x2のタイルに分ける)
    では、原点はSE(南東)タイル(1, 1)に丸め込まれる。
    """
    assert lonlat_to_tile(0.0, 0.0, 1) == (1, 1)
    assert lonlat_to_tile(0.0, 0.0, 4) == (8, 8)


def test_lonlat_to_tile_x_increases_with_longitude() -> None:
    x_west, _ = lonlat_to_tile(135.0, 35.0, 13)
    x_east, _ = lonlat_to_tile(145.0, 35.0, 13)
    assert x_east > x_west


def test_lonlat_to_tile_y_decreases_with_latitude() -> None:
    # タイルのy座標は北ほど小さい(標準のスリッピータイル規約)
    _, y_south = lonlat_to_tile(139.0, 30.0, 13)
    _, y_north = lonlat_to_tile(139.0, 45.0, 13)
    assert y_north < y_south


def test_tiles_covering_bbox_is_a_rectangle() -> None:
    bbox = BBox(min_lon=139.70, min_lat=35.65, max_lon=139.80, max_lat=35.75)
    tiles = tiles_covering_bbox(bbox, 13)

    xs = {x for x, _ in tiles}
    ys = {y for _, y in tiles}
    assert len(tiles) == len(xs) * len(ys)


def test_tiles_covering_bbox_all_prefectures_produce_tiles() -> None:
    """47都道府県ぶんの近似矩形すべてで、タイルが1枚以上出ること。"""
    for code, bbox in PREFECTURE_BBOX.items():
        tiles = tiles_covering_bbox(bbox, 13)
        assert len(tiles) > 0, f"prefecture {code} produced no tiles"


def test_admin_code_prefecture_extracts_leading_digits() -> None:
    assert admin_code_prefecture(13101) == "13"
    assert admin_code_prefecture("13101") == "13"
    assert admin_code_prefecture(1101) == "01"  # 先頭ゼロ落ちを補う
    assert admin_code_prefecture(None) is None
    assert admin_code_prefecture("not-a-code") is None


def test_dataset_specs_cover_six_of_seven_layer_types() -> None:
    from app.models.gis_layer import GIS_LAYER_TYPES

    assert set(REINFOLIB_DATASET_SPECS) == set(GIS_LAYER_TYPES) - {"elevation_slope_mesh"}


# =============================================================================
# Client
# =============================================================================
def test_fetch_tile_returns_geojson(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(httpx, "get", stub_transport(FEATURE_COLLECTION, calls=calls))

    client = ReinfolibClient(api_key="test-key")
    result = client.fetch_tile("XKT006", z=13, x=7261, y=3227)

    assert result == FEATURE_COLLECTION
    assert calls[0].endswith("/XKT006")


def test_fetch_tile_retries_on_server_error_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 2:
            return httpx.Response(503, request=httpx.Request("GET", url))
        return httpx.Response(
            200,
            content=json.dumps(FEATURE_COLLECTION).encode(),
            headers={"Content-Type": "application/json"},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    client = ReinfolibClient(api_key="test-key")

    result = client.fetch_tile("XKT006", z=13, x=1, y=1)
    assert result == FEATURE_COLLECTION
    assert attempts["n"] == 2


def test_fetch_tile_raises_on_client_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", stub_transport({"error": "bad key"}, status_code=401))

    client = ReinfolibClient(api_key="wrong-key")
    with pytest.raises(ReinfolibUnavailableError):
        client.fetch_tile("XKT006", z=13, x=1, y=1)


def test_fetch_tile_raises_after_exhausting_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpx, "get", stub_transport({}, status_code=503))

    client = ReinfolibClient(api_key="test-key")
    with pytest.raises(ReinfolibUnavailableError):
        client.fetch_tile("XKT006", z=13, x=1, y=1)


# =============================================================================
# 設定(APIキー未設定/設定済み)
# =============================================================================
def test_get_reinfolib_client_raises_when_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REINFOLIB_API_KEY", "")
    get_settings.cache_clear()
    reset_reinfolib_client()

    with pytest.raises(ReinfolibNotConfiguredError):
        get_reinfolib_client()

    get_settings.cache_clear()
    reset_reinfolib_client()


def test_get_reinfolib_client_returns_client_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REINFOLIB_API_KEY", "test-key")
    get_settings.cache_clear()
    reset_reinfolib_client()

    assert isinstance(get_reinfolib_client(), ReinfolibClient)

    get_settings.cache_clear()
    reset_reinfolib_client()
