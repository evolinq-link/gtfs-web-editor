"""仕様版の推定のテスト（設計書 A-5-0 / G-1）。

**推定であって断定ではない。** ここで固定したいのは 2 点である。

  1. 版に固有のファイル・列から妥当な版を導けること
  2. **判定できないときに勝手に決め込まないこと**（`unknown` + `confident=False`）

誤って jp_4 と決め込むと、旧版のフィードが第4.0版のルールで検証されて
大量の ERROR が出る。「分からない」と言えることが実用上の要である。
"""

from __future__ import annotations

import pytest

from app.gtfs.version_detect import detect_version, uses_legacy_jp_extensions

BASE_FILES = frozenset(
    {
        "agency.txt",
        "stops.txt",
        "routes.txt",
        "trips.txt",
        "stop_times.txt",
        "calendar.txt",
    }
)

JP_REQUIRED = frozenset({"translations.txt", "fare_attributes.txt"})


# =============================================================================
# 版の判定
# =============================================================================
def test_routes_jp_means_jp2() -> None:
    """`routes_jp.txt` は第3版で廃止されたので、あれば旧版と断定できる。"""
    detection = detect_version(filenames=BASE_FILES | {"routes_jp.txt", "translations.txt"})

    assert detection.version == "jp_2"
    assert detection.confident is True
    assert "routes_jp.txt" in detection.reason


def test_pattern_jp_means_jp3() -> None:
    detection = detect_version(filenames=BASE_FILES | {"pattern_jp.txt"} | JP_REQUIRED)

    assert detection.version == "jp_3"
    assert detection.confident is True


@pytest.mark.parametrize("filename", ["agency_jp.txt", "office_jp.txt"])
def test_jp_extension_files_mean_jp3(filename: str) -> None:
    """第4.0版では作成不要になったファイル。あれば第3版と見る。"""
    detection = detect_version(filenames=BASE_FILES | {filename} | JP_REQUIRED)

    assert detection.version == "jp_3"
    assert filename in detection.reason


def test_routes_jp_wins_over_pattern_jp() -> None:
    """両方あるときは**古い方**を採る。

    新しい版のフィードに古いファイルが混ざることはあるが、逆は起こらない。
    """
    detection = detect_version(filenames=BASE_FILES | {"routes_jp.txt", "pattern_jp.txt"})

    assert detection.version == "jp_2"


def test_jp4_when_required_files_present_without_jp_extensions() -> None:
    detection = detect_version(filenames=BASE_FILES | JP_REQUIRED)

    assert detection.version == "jp_4"
    assert detection.confident is True


def test_jp4_reason_mentions_jp_columns() -> None:
    """JP 拡張列は判定の補強材料として理由に載せる（UI に表示する）。"""
    detection = detect_version(
        filenames=BASE_FILES | JP_REQUIRED,
        trips_columns=frozenset({"trip_id", "jp_trip_desc"}),
    )

    assert detection.version == "jp_4"
    assert "JP 拡張列" in detection.reason


def test_international_when_nothing_jp_specific() -> None:
    detection = detect_version(filenames=BASE_FILES | {"shapes.txt", "feed_info.txt"})

    assert detection.version == "international"
    assert detection.confident is True


# =============================================================================
# 判定不能
# =============================================================================
def test_unknown_when_only_translations_present() -> None:
    """`translations.txt` だけでは JP か国際標準か決まらない。

    translations.txt は国際標準にもあるファイルである。片方だけを根拠に
    jp_4 と決め込まないことを固定する。
    """
    detection = detect_version(filenames=BASE_FILES | {"translations.txt"})

    assert detection.version == "unknown"
    assert detection.confident is False
    assert "translations.txt あり" in detection.reason


def test_unknown_when_jp_columns_without_jp_files() -> None:
    """JP 拡張列はあるが JP 必須ファイルが無い、という中途半端な構成。"""
    detection = detect_version(
        filenames=BASE_FILES,
        routes_columns=frozenset({"route_id", "jp_parent_route_id"}),
    )

    assert detection.version == "unknown"
    assert detection.confident is False
    assert "routes に JP 拡張列あり" in detection.reason


def test_unknown_reason_guides_the_user() -> None:
    """理由には手動指定できることを書く（UI 設計 6章）。"""
    detection = detect_version(filenames=frozenset({"stops.txt", "fare_attributes.txt"}))

    assert detection.version == "unknown"
    assert "手動" in detection.reason


# =============================================================================
# 旧版拡張ファイルの検出
# =============================================================================
def test_uses_legacy_jp_extensions_lists_only_legacy_files() -> None:
    found = uses_legacy_jp_extensions(
        BASE_FILES | {"agency_jp.txt", "office_jp.txt", "translations.txt"}
    )

    assert found == frozenset({"agency_jp.txt", "office_jp.txt"})


def test_uses_legacy_jp_extensions_empty_for_jp4() -> None:
    assert uses_legacy_jp_extensions(BASE_FILES | JP_REQUIRED) == frozenset()
