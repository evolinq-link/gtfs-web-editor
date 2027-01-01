"""経路探索のテスト（要件21 / 22 / 設計書 H-1・H-2）。

**M7 の受入条件を直接検証する。**
  - Fake Adapter で **DB も外部サービスも使わず**テストが通る
  - `routing.engine=none` でも手動 Shape 編集が影響を受けない
    （= 経路探索は 409 を返すが、他の API は動く）
"""

from __future__ import annotations

import pytest

from app.errors import AppError
from app.integrations.routing import (
    FakeRoutingAdapter,
    GraphHopperAdapter,
    NullRoutingAdapter,
    OpenRouteServiceAdapter,
    Waypoint,
    get_routing_adapter,
    reset_routing_adapter,
)
from app.integrations.routing.valhalla import ValhallaAdapter, decode_polyline6
from app.services.shape_candidate_service import simplify, simplify_result

# 富山駅前あたりの座標（実データに近い緯度で試す）
TOYAMA = Waypoint(lat=36.7010, lon=137.2130)
NEARBY = Waypoint(lat=36.7100, lon=137.2200)
FAR = Waypoint(lat=36.7500, lon=137.2600)


# =============================================================================
# 未構成のエンジン（設計書 H-1）
# =============================================================================
def test_null_adapter_reports_not_configured() -> None:
    """**未構成は正常な状態。** 例外ではなく宣言として返す。"""
    capabilities = NullRoutingAdapter().capabilities()

    assert capabilities.configured is False
    assert capabilities.engine == "none"
    # 理由を返す。画面が「なぜ使えないか」を出せるようにするため
    assert capabilities.reason


def test_null_adapter_route_raises_conflict() -> None:
    """経路探索の要求は 409。**手動編集の API は影響を受けない。**"""
    with pytest.raises(AppError) as exc_info:
        NullRoutingAdapter().route([TOYAMA, NEARBY], costing="bus")

    assert exc_info.value.code == "ROUTING_NOT_CONFIGURED"
    assert exc_info.value.http_status == 409


def test_default_settings_select_null_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """既定は未構成。経路探索を使わない運用が既定である。"""
    monkeypatch.delenv("ROUTING_ENGINE", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()
    reset_routing_adapter()

    assert isinstance(get_routing_adapter(), NullRoutingAdapter)

    get_settings.cache_clear()
    reset_routing_adapter()


def test_fake_engine_can_be_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROUTING_ENGINE", "fake")
    from app.config import get_settings

    get_settings.cache_clear()
    reset_routing_adapter()

    adapter = get_routing_adapter()
    assert isinstance(adapter, FakeRoutingAdapter)
    # base_url を要求しない（外部サービスを持たないため）
    assert get_settings().routing_configured is True

    get_settings.cache_clear()
    reset_routing_adapter()


def test_fake_engine_is_rejected_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    """**本番では fake を拒否する。** 道路形状に従わない結果を保存させない。"""
    monkeypatch.setenv("ROUTING_ENGINE", "fake")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SESSION_SECRET", "routing-test-session-secret-0123456789")
    monkeypatch.setenv("MFA_ENCRYPTION_KEY", "routing-test-mfa-key-0123456789abcdef")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://gtfs:strong-db-password@localhost:5432/gtfs"
    )
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "")
    from app.config import Settings, get_settings

    get_settings.cache_clear()
    with pytest.raises(ValueError, match="fake"):
        Settings()

    get_settings.cache_clear()
    reset_routing_adapter()


# =============================================================================
# Fake Adapter（DB も外部サービスも使わない）
# =============================================================================
def test_fake_adapter_capabilities() -> None:
    capabilities = FakeRoutingAdapter().capabilities()

    assert capabilities.configured is True
    assert capabilities.default_costing == "bus"
    values = {item.value for item in capabilities.costings}
    assert "bus" in values
    assert capabilities.max_waypoints > 0


def test_fake_adapter_returns_geometry_and_distance() -> None:
    result = FakeRoutingAdapter().route([TOYAMA, NEARBY], costing="bus")

    assert len(result.coordinates) > 2
    # 先頭と末尾は指定した地点そのもの
    assert result.coordinates[0] == pytest.approx((TOYAMA.lon, TOYAMA.lat))
    assert result.coordinates[-1] == pytest.approx((NEARBY.lon, NEARBY.lat))
    # 直線距離としてもっともらしい範囲（約 1.2km）
    assert 800 < result.distance_m < 2_000
    assert result.duration_s > 0
    assert result.engine == "fake"


def test_fake_adapter_warns_that_it_is_not_real() -> None:
    """**テスト用であることを応答で明示する。** 本番の結果と誤認させない。"""
    result = FakeRoutingAdapter().route([TOYAMA, NEARBY], costing="bus")

    assert any(item["code"] == "FAKE_ENGINE" for item in result.warnings)


def test_fake_adapter_splits_legs_at_break_points() -> None:
    """`via` は区間を区切らない（設計書 H-2 の waypoint 種別）。"""
    adapter = FakeRoutingAdapter()

    with_via = adapter.route(
        [TOYAMA, Waypoint(lat=NEARBY.lat, lon=NEARBY.lon, type="via"), FAR], costing="bus"
    )
    with_break = adapter.route([TOYAMA, NEARBY, FAR], costing="bus")

    assert len(with_via.legs) == 1
    assert len(with_break.legs) == 2


def test_fake_adapter_rejects_single_waypoint() -> None:
    with pytest.raises(AppError) as exc_info:
        FakeRoutingAdapter().route([TOYAMA], costing="bus")

    assert exc_info.value.code == "ROUTING_NO_ROUTE"


def test_fake_adapter_rejects_too_many_waypoints() -> None:
    points = [Waypoint(lat=36.7 + index * 0.001, lon=137.2) for index in range(80)]

    with pytest.raises(AppError) as exc_info:
        FakeRoutingAdapter().route(points, costing="bus")

    assert exc_info.value.code == "ROUTING_TOO_MANY_WAYPOINTS"
    assert exc_info.value.details["max_waypoints"] > 0


def test_fake_adapter_rejects_duplicate_points() -> None:
    """同じ座標が並ぶフィードは実在する。経路にならないことを明示する。"""
    with pytest.raises(AppError) as exc_info:
        FakeRoutingAdapter().route([TOYAMA, TOYAMA], costing="bus")

    assert exc_info.value.code == "ROUTING_NO_ROUTE"


def test_costing_changes_duration_not_distance() -> None:
    adapter = FakeRoutingAdapter()

    bus = adapter.route([TOYAMA, FAR], costing="bus")
    car = adapter.route([TOYAMA, FAR], costing="auto")

    assert bus.distance_m == pytest.approx(car.distance_m)
    assert bus.duration_s > car.duration_s


def test_route_result_has_no_persistence_identifiers() -> None:
    """**保存用の ID を含めない**（要件22）。

    応答に `shape_pk` を含めると「探索したら保存された」と誤解される。
    保存は Shape 編集 API だけが行う。
    """
    payload = FakeRoutingAdapter().route([TOYAMA, NEARBY], costing="bus").to_dict()

    serialized = str(payload)
    assert "shape_pk" not in serialized
    assert "shape_id" not in serialized
    assert payload["geometry"]["type"] == "LineString"


# =============================================================================
# 簡略化（設計書 H-3）
# =============================================================================
def test_simplify_keeps_endpoints() -> None:
    coordinates = [(137.20 + index * 0.001, 36.70) for index in range(20)]

    reduced = simplify(coordinates, tolerance_m=5.0)

    assert reduced[0] == coordinates[0]
    assert reduced[-1] == coordinates[-1]
    # 直線上の点なので大幅に減る
    assert len(reduced) < len(coordinates)


def test_simplify_preserves_corners() -> None:
    """**曲がり角は残す。** 形が変わると経路として別物になる。"""
    coordinates = [
        (137.200, 36.700),
        (137.205, 36.700),
        (137.210, 36.700),
        # ここで直角に曲がる
        (137.210, 36.710),
        (137.210, 36.720),
    ]

    reduced = simplify(coordinates, tolerance_m=10.0)

    assert (137.210, 36.700) in reduced


def test_simplify_noop_for_short_lines() -> None:
    coordinates = [(137.2, 36.7), (137.3, 36.8)]

    assert simplify(coordinates, tolerance_m=50.0) == coordinates


def test_simplify_result_reports_reduction() -> None:
    """**どれだけ減らしたかを返す。** 黙って間引くと「点が消えた」に見える。"""
    result = FakeRoutingAdapter().route([TOYAMA, NEARBY, FAR], costing="bus")

    payload = simplify_result(result, tolerance_m=30.0)

    assert payload["simplification"]["input_points"] == len(result.coordinates)
    assert payload["simplification"]["output_points"] == payload["point_count"]
    assert payload["simplification"]["tolerance_m"] == 30.0


def test_simplify_result_without_tolerance_is_untouched() -> None:
    result = FakeRoutingAdapter().route([TOYAMA, NEARBY], costing="bus")

    payload = simplify_result(result, tolerance_m=None)

    assert payload["simplification"] is None
    assert payload["point_count"] == len(result.coordinates)


# =============================================================================
# Valhalla の応答解釈（外部サービスへは接続しない）
# =============================================================================
def encode_polyline6(coordinates: list[tuple[float, float]]) -> str:
    """テスト用のエンコーダ（[経度, 緯度] → polyline6）。

    デコーダと対にして**精度 1e-6 を往復で確かめる**ために置く。実装側は
    デコードだけを持つ（Valhalla へ送るのは JSON なので符号化は不要）。
    """

    def emit(value: int) -> str:
        value = ~(value << 1) if value < 0 else value << 1
        chunks = []
        while value >= 0x20:
            chunks.append(chr((0x20 | (value & 0x1F)) + 63))
            value >>= 5
        chunks.append(chr(value + 63))
        return "".join(chunks)

    output: list[str] = []
    previous_lat = 0
    previous_lon = 0
    for lon, lat in coordinates:
        lat_e6 = round(lat * 1e6)
        lon_e6 = round(lon * 1e6)
        output.append(emit(lat_e6 - previous_lat))
        output.append(emit(lon_e6 - previous_lon))
        previous_lat, previous_lon = lat_e6, lon_e6
    return "".join(output)


def test_decode_polyline6_round_trips_at_micro_degrees() -> None:
    """**精度 1e-6 で復号する。**

    Google polyline（1e-5）と取り違えると、日本の座標が 10 倍ずれた場所
    （赤道付近）へ飛ぶ。往復で確かめる。
    """
    original = [(137.213000, 36.701000), (137.220000, 36.710000), (137.260000, 36.750000)]

    decoded = decode_polyline6(encode_polyline6(original))

    assert len(decoded) == len(original)
    for (lon, lat), (expected_lon, expected_lat) in zip(decoded, original, strict=True):
        assert lat == pytest.approx(expected_lat, abs=1e-6)
        assert lon == pytest.approx(expected_lon, abs=1e-6)


def test_decode_polyline6_would_be_wrong_at_1e5() -> None:
    """1e-5 で解釈した場合とは 10 倍ずれることを固定しておく。"""
    decoded = decode_polyline6(encode_polyline6([(137.213, 36.701)]))

    assert decoded[0][1] == pytest.approx(36.701, abs=1e-6)
    # 1e-5 で解釈していたら 367.01 相当（緯度としてありえない値）になる
    assert decoded[0][1] * 10 > 90


def test_valhalla_parses_legs_and_summary() -> None:
    adapter = ValhallaAdapter("http://valhalla.invalid")

    body = {
        "trip": {
            "legs": [
                {"shape": "_gpsjAo}_|X_pR_pR", "summary": {"length": 1.2, "time": 216.0}},
                {"shape": "_gpsjAo}_|X_pR_pR", "summary": {"length": 0.8, "time": 144.0}},
            ],
            "summary": {"length": 2.0, "time": 360.0},
        }
    }

    result = adapter._parse(body, "bus")

    # Valhalla は km で返す（units=kilometers）ので m へ直す
    assert result.distance_m == pytest.approx(2_000.0)
    assert result.duration_s == pytest.approx(360.0)
    assert len(result.legs) == 2
    assert result.legs[0].distance_m == pytest.approx(1_200.0)
    assert result.coordinates


def test_valhalla_rejects_unparseable_body() -> None:
    adapter = ValhallaAdapter("http://valhalla.invalid")

    with pytest.raises(AppError) as exc_info:
        adapter._parse({"unexpected": True}, "bus")

    assert exc_info.value.code == "ROUTING_ENGINE_ERROR"


def test_valhalla_capabilities_when_unreachable() -> None:
    """**到達できないときも例外にしない。**

    画面が「経路探索は使えないが編集はできる」状態を描けるようにするため
    （設計書 H-1）。
    """
    adapter = ValhallaAdapter("http://valhalla.invalid:9")

    capabilities = adapter.capabilities()

    assert capabilities.configured is False
    assert capabilities.reason


# =============================================================================
# ホスト型 API（GraphHopper）の設定（設計書 C-5）
#
# API キーは利用者ごとの設定になった（`users.routing_api_key_encrypted`）ため、
# `ROUTING_ENGINE=graphhopper` 自体は起動時に鍵の有無を検査しない。
# 「その利用者が鍵を登録しているか」は `get_routing_adapter(user_api_key=...)`
# の呼び出し時に決まる。
# =============================================================================
def test_graphhopper_engine_without_user_key_selects_null_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """エンジンは有効でも、利用者本人が鍵を登録していなければ未構成扱い。"""
    monkeypatch.setenv("ROUTING_ENGINE", "graphhopper")
    from app.config import get_settings

    get_settings.cache_clear()

    adapter = get_routing_adapter(None)

    assert isinstance(adapter, NullRoutingAdapter)
    assert "API キー" in (adapter.capabilities().reason or "")

    get_settings.cache_clear()


def test_graphhopper_engine_with_user_key_selects_graphhopper_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROUTING_ENGINE", "graphhopper")
    from app.config import get_settings

    get_settings.cache_clear()

    assert isinstance(get_routing_adapter("test-key"), GraphHopperAdapter)

    get_settings.cache_clear()


# =============================================================================
# GraphHopper（ホスト型 API / 設計書 C-5）
# =============================================================================
def test_graphhopper_capabilities_without_key() -> None:
    """**鍵が無ければ未構成。** 接続確認をしないので、これだけで判定する。"""
    capabilities = GraphHopperAdapter("").capabilities()

    assert capabilities.configured is False
    assert capabilities.reason


def test_graphhopper_capabilities_with_key_does_not_call_network() -> None:
    """鍵があれば構成済みと宣言する（無料枠を消費する接続確認はしない）。"""
    capabilities = GraphHopperAdapter("test-key").capabilities()

    assert capabilities.configured is True
    assert capabilities.supports_map_matching is False
    values = {item.value for item in capabilities.costings}
    assert "bus" in values


def test_graphhopper_parses_path_and_summary() -> None:
    adapter = GraphHopperAdapter("test-key")

    body = {
        "paths": [
            {
                "points": {"type": "LineString", "coordinates": [[137.21, 36.70], [137.22, 36.71]]},
                "distance": 1234.5,
                # GraphHopper はミリ秒
                "time": 90_000,
            }
        ]
    }

    result = adapter._parse(body, "bus")

    assert result.distance_m == pytest.approx(1234.5)
    assert result.duration_s == pytest.approx(90.0)
    assert result.coordinates == [(137.21, 36.70), (137.22, 36.71)]
    assert result.engine == "graphhopper"


def test_graphhopper_rejects_unparseable_body() -> None:
    adapter = GraphHopperAdapter("test-key")

    with pytest.raises(AppError) as exc_info:
        adapter._parse({"unexpected": True}, "bus")

    assert exc_info.value.code == "ROUTING_ENGINE_ERROR"


def test_graphhopper_rejects_single_waypoint() -> None:
    with pytest.raises(AppError) as exc_info:
        GraphHopperAdapter("test-key").route([TOYAMA], costing="bus")

    assert exc_info.value.code == "ROUTING_NO_ROUTE"


def test_graphhopper_rejects_too_many_waypoints() -> None:
    many = [TOYAMA] * 51
    with pytest.raises(AppError) as exc_info:
        GraphHopperAdapter("test-key").route(many, costing="bus")

    assert exc_info.value.code == "ROUTING_TOO_MANY_WAYPOINTS"


# =============================================================================
# OpenRouteService（ホスト型 API / 設計書 C-5）
# =============================================================================
def test_openrouteservice_capabilities_without_key() -> None:
    capabilities = OpenRouteServiceAdapter("").capabilities()

    assert capabilities.configured is False
    assert capabilities.reason


def test_openrouteservice_capabilities_with_key_does_not_call_network() -> None:
    capabilities = OpenRouteServiceAdapter("test-key").capabilities()

    assert capabilities.configured is True
    # ホスト型 API にはマップマッチングが無い（設計書 C-5）
    assert capabilities.supports_map_matching is False


def test_openrouteservice_parses_geojson_feature() -> None:
    adapter = OpenRouteServiceAdapter("test-key")

    body = {
        "features": [
            {
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[137.21, 36.70], [137.22, 36.71]],
                },
                "properties": {"summary": {"distance": 987.6, "duration": 120.0}},
            }
        ]
    }

    result = adapter._parse(body, "bus")

    assert result.distance_m == pytest.approx(987.6)
    assert result.duration_s == pytest.approx(120.0)
    assert result.coordinates == [(137.21, 36.70), (137.22, 36.71)]
    assert result.engine == "openrouteservice"


def test_openrouteservice_rejects_unparseable_body() -> None:
    adapter = OpenRouteServiceAdapter("test-key")

    with pytest.raises(AppError) as exc_info:
        adapter._parse({"unexpected": True}, "bus")

    assert exc_info.value.code == "ROUTING_ENGINE_ERROR"


def test_openrouteservice_rejects_single_waypoint() -> None:
    with pytest.raises(AppError) as exc_info:
        OpenRouteServiceAdapter("test-key").route([TOYAMA], costing="bus")

    assert exc_info.value.code == "ROUTING_NO_ROUTE"
