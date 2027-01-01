"""GTFS 時刻・日付のテスト（要件11）。

**24 時間超の時刻**が正しく扱えることがこのシステムの前提である。
ここが崩れると深夜便のデータが壊れる。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.gtfs.gtfs_time import (
    GtfsDateError,
    GtfsTimeError,
    crosses_midnight,
    format_date,
    format_time,
    parse_date,
    parse_time,
    shift_time,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("00:00:00", 0),
        ("07:05:00", 25_500),
        # 時の 1 桁を許す
        ("7:05:00", 25_500),
        # 秒の省略を許す
        ("7:05", 25_500),
        ("23:59:59", 86_399),
        # **24 時間超**。TIME 型では表現できない
        ("24:00:00", 86_400),
        ("25:30:00", 91_800),
        ("26:15:30", 94_530),
        # 100 時間超も理論上は正当
        ("100:00:00", 360_000),
    ],
)
def test_parse_time(text: str, expected: int) -> None:
    assert parse_time(text) == expected


def test_parse_time_accepts_surrounding_whitespace() -> None:
    assert parse_time("  07:05:00  ") == 25_500


@pytest.mark.parametrize("empty", [None, "", "   "])
def test_parse_time_treats_empty_as_none(empty: str | None) -> None:
    """空欄は 0 ではなく None。

    arrival_time だけ空という行も GTFS では正当なので、欠落を 0 に丸めては
    いけない（そうすると深夜 0 時発の便になってしまう）。
    """
    assert parse_time(empty) is None


@pytest.mark.parametrize(
    "invalid",
    ["not-a-time", "07:60:00", "07:05:60", "7", "07-05-00", "-01:00:00", "07:5:00"],
)
def test_parse_time_rejects_invalid(invalid: str) -> None:
    with pytest.raises(GtfsTimeError):
        parse_time(invalid)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "00:00:00"),
        (25_500, "07:05:00"),
        (86_400, "24:00:00"),
        (91_800, "25:30:00"),
        (360_000, "100:00:00"),
    ],
)
def test_format_time(seconds: int, expected: str) -> None:
    assert format_time(seconds) == expected


def test_format_time_none_is_empty_string() -> None:
    assert format_time(None) == ""


def test_time_round_trip_preserves_over_24h() -> None:
    """**往復して 25:30:00 が保たれること**（要件28 の前提）。"""
    for text in ("00:00:00", "07:05:00", "24:00:00", "25:30:00", "26:15:30"):
        assert format_time(parse_time(text)) == text


def test_seconds_omitted_input_is_normalized() -> None:
    """秒省略は正規化される。意味は同じなので許容範囲（設計書 G-2）。"""
    assert format_time(parse_time("7:05")) == "07:05:00"


def test_shift_time_crosses_midnight_naturally() -> None:
    """23:50 + 20 分 = 24:10。秒の整数なので特別な処理が要らない。"""
    assert format_time(shift_time(parse_time("23:50:00"), 20 * 60)) == "24:10:00"


def test_shift_time_keeps_none() -> None:
    assert shift_time(None, 600) is None


def test_shift_time_can_go_negative() -> None:
    """負値は例外にせず返す。

    判定は呼び出し側（時刻シフト Service）が行い、DB の CHECK に到達させない
    （要件18）。
    """
    assert shift_time(parse_time("00:10:00"), -20 * 60) == -600


def test_crosses_midnight() -> None:
    assert crosses_midnight(parse_time("23:59:59")) is False
    assert crosses_midnight(parse_time("24:00:00")) is True
    assert crosses_midnight(None) is False


# -----------------------------------------------------------------------------
def test_parse_date() -> None:
    assert parse_date("20260401") == date(2026, 4, 1)


@pytest.mark.parametrize("empty", [None, "", "  "])
def test_parse_date_empty_is_none(empty: str | None) -> None:
    assert parse_date(empty) is None


@pytest.mark.parametrize(
    "invalid", ["2026-04-01", "2026/04/01", "202604", "abcdefgh", "20260431", "20260230"]
)
def test_parse_date_rejects_invalid(invalid: str) -> None:
    with pytest.raises(GtfsDateError):
        parse_date(invalid)


def test_format_date_keeps_gtfs_notation() -> None:
    """ISO 8601 へ変換しない。GTFS 由来の値は GTFS の表記を保つ（API 設計 1-9）。"""
    assert format_date(date(2026, 4, 1)) == "20260401"
    assert format_date(None) == ""


def test_date_round_trip() -> None:
    for text in ("20260401", "20260930", "20261231"):
        assert format_date(parse_date(text)) == text
