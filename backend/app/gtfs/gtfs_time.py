"""GTFS の時刻と日付（要件11 / 設計書 D-1 原則3・G-2）。

**GTFS 時刻を SQL の TIME 型で保存してはいけない。** GTFS では 24 時間を超える
時刻が正当である（深夜便を「前日の 25:30」と表現する）。TIME 型は 24:00:00 以降を
表現できないため、`seconds_since_midnight` の整数で保持する。

    "25:30:00" → 91800
    91800      → "25:30:00"

日付は `YYYYMMDD` と DATE を相互変換する。時刻と違い特殊性が無く、日付演算
（有効期間の算出・カレンダー UI）の恩恵が大きいため DATE 型で保持する。
"""

from __future__ import annotations

import re
from datetime import date

# H:MM:SS / HH:MM:SS / H:MM（秒省略）を受ける。
# 時は 2 桁を超えうる（GTFS では 100 時間超も理論上は正当）。
_TIME_PATTERN = re.compile(r"^(\d{1,3}):([0-5]\d)(?::([0-5]\d))?$")
_DATE_PATTERN = re.compile(r"^(\d{4})(\d{2})(\d{2})$")

SECONDS_PER_DAY = 86_400


class GtfsTimeError(ValueError):
    """GTFS 時刻として解釈できない。"""


class GtfsDateError(ValueError):
    """GTFS 日付として解釈できない。"""


def parse_time(value: str | None) -> int | None:
    """GTFS 時刻を「午前 0 時からの秒数」へ変換する。

    空文字と None は None を返す（値なし）。GTFS では arrival_time だけ空という
    行も正当なので、欠落を 0 に丸めてはいけない。

    許容する入力（設計書 G-2）:
        "07:05:00" → 25500
        "7:05:00"  → 25500   （時の 1 桁を許す）
        "7:05"     → 25500   （秒の省略を許す）
        "25:30:00" → 91800   （24 時間超）
    """
    if value is None:
        return None

    # **多数派の "HH:MM:SS" は正規表現を通さない。**
    # stop_times では 2 列 × 数百万行がここを通り、実測で取り込み時間の
    # 数 % を占める（プロファイル上位）。桁と区切りを直接見るだけで済む。
    if len(value) == 8 and value[2] == ":" and value[5] == ":":
        hh, mm, ss = value[0:2], value[3:5], value[6:8]
        # `isdecimal` を使う（`isdigit` は上付き数字 ² に True を返すが
        # `int()` は受けないため、正規表現の `\d` と挙動が食い違う）。
        if hh.isdecimal() and mm.isdecimal() and ss.isdecimal():
            minutes, seconds = int(mm), int(ss)
            if minutes < 60 and seconds < 60:
                return int(hh) * 3600 + minutes * 60 + seconds

    text = value.strip()
    if not text:
        return None

    match = _TIME_PATTERN.match(text)
    if match is None:
        raise GtfsTimeError(f"GTFS 時刻として解釈できません: {value!r}")

    raw_hours, raw_minutes, raw_seconds = match.groups()
    return int(raw_hours) * 3600 + int(raw_minutes) * 60 + int(raw_seconds or 0)


def format_time(seconds: int | None) -> str:
    """秒数を GTFS 時刻表記へ戻す。None は空文字（CSV の空欄）。

    時は 2 桁ゼロ埋めを基本とし、24 時間超はそのまま桁を増やす
    （`25:30:00` / `100:00:00`）。
    """
    if seconds is None:
        return ""
    if seconds < 0:
        raise GtfsTimeError(f"負の秒数は GTFS 時刻にできません: {seconds}")

    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def shift_time(seconds: int | None, delta: int) -> int | None:
    """時刻をずらす。None はそのまま None。

    24 時間超は自然に維持される（`23:50 + 20 分 = 24:10`）。負値になる場合は
    例外にせず負のまま返し、判定は呼び出し側（時刻シフト Service）が行う。
    DB の CHECK に到達させないため、適用前に検査する設計にしている（要件18）。
    """
    if seconds is None:
        return None
    return seconds + delta


def crosses_midnight(seconds: int | None) -> bool:
    """24:00:00 以降かどうか。UI の警告表示に使う。"""
    return seconds is not None and seconds >= SECONDS_PER_DAY


def parse_date(value: str | None) -> date | None:
    """`YYYYMMDD` を date へ。空文字と None は None。"""
    if value is None:
        return None

    text = value.strip()
    if not text:
        return None

    match = _DATE_PATTERN.match(text)
    if match is None:
        raise GtfsDateError(f"GTFS 日付として解釈できません: {value!r}（YYYYMMDD 形式）")

    year, month, day = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError as exc:
        # 20260231 のような存在しない日付
        raise GtfsDateError(f"存在しない日付です: {value!r}") from exc


def format_date(value: date | None) -> str:
    """date を `YYYYMMDD` へ。None は空文字。

    ISO 8601 へ変換しない。GTFS 由来の値は GTFS の表記を保つ（API 設計 1-9）。
    """
    if value is None:
        return ""
    return f"{value.year:04d}{value.month:02d}{value.day:02d}"
