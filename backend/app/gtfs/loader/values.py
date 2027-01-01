"""CSV の値を DB の値へ変換する（設計書 G-2）。

**不正な値で行を落とさず、指摘として記録して読み進める。** 1 つのセルが
壊れているだけでファイル全体を失うと、要件12 の「ERROR があっても閲覧可能」が
成立しない。
"""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal, InvalidOperation

from app.gtfs.gtfs_time import GtfsDateError, GtfsTimeError, parse_date, parse_time
from app.gtfs.issues import IssueCollector
from app.gtfs.validation.codes import Code


class ValueParser:
    """1 ファイル分の値変換。失敗を `collector` へ記録する。"""

    __slots__ = ("_collector", "_filename", "_gtfs_id", "_line", "_table")

    def __init__(self, filename: str, collector: IssueCollector, table: str | None = None) -> None:
        self._filename = filename
        self._collector = collector
        self._table = table
        self._line = 0
        self._gtfs_id: str | None = None

    def at(self, line_number: int, gtfs_id: str | None = None) -> None:
        """現在処理している行を設定する。指摘に行番号を載せるため。"""
        self._line = line_number
        self._gtfs_id = gtfs_id

    def _report(self, code: str, message: str, column: str) -> None:
        self._collector.error(
            code,
            message,
            filename=self._filename,
            line_number=self._line,
            column_name=column,
            entity_table=self._table,
            entity_gtfs_id=self._gtfs_id,
        )

    # -------------------------------------------------------------------------
    def reject(self, code: str, message: str, column: str) -> None:
        """呼び出し側で検出した不正値を指摘する。"""
        self._report(code, message, column)

    def text(self, value: str | None) -> str | None:
        return value

    def bounded_text(self, value: str | None, column: str, *, max_length: int) -> str | None:
        """DB の列長を超える文字列を指摘して None にする。"""
        if value is None:
            return None
        if len(value) > max_length:
            self._report(
                Code.VALUE_TOO_LONG,
                f"{column} が長すぎます（{max_length} 文字まで）",
                column,
            )
            return None
        return value

    def integer(self, value: str | None, column: str) -> int | None:
        if value is None:
            return None
        try:
            return int(value)
        except ValueError:
            self._report(Code.INVALID_INTEGER, f"{column} が整数ではありません: {value!r}", column)
            return None

    def number(self, value: str | None, column: str) -> float | None:
        if value is None:
            return None
        try:
            parsed = float(value)
        except ValueError:
            self._report(Code.INVALID_NUMBER, f"{column} が数値ではありません: {value!r}", column)
            return None
        if not math.isfinite(parsed):
            self._report(
                Code.INVALID_NUMBER,
                f"{column} が有限の数値ではありません: {value!r}",
                column,
            )
            return None
        return parsed

    def decimal(
        self,
        value: str | None,
        column: str,
        *,
        max_integer_digits: int | None = None,
        scale: int | None = None,
        non_negative: bool = False,
    ) -> Decimal | None:
        """運賃の金額。丸め誤差を避けるため Decimal で扱う。"""
        if value is None:
            return None
        try:
            parsed = Decimal(value)
        except InvalidOperation:
            self._report(Code.INVALID_NUMBER, f"{column} が数値ではありません: {value!r}", column)
            return None
        if not parsed.is_finite():
            self._report(
                Code.INVALID_NUMBER,
                f"{column} が有限の数値ではありません: {value!r}",
                column,
            )
            return None
        if non_negative and parsed < 0:
            self._report(
                Code.INVALID_NUMBER,
                f"{column} に負の数は指定できません: {value!r}",
                column,
            )
            return None
        if max_integer_digits is not None:
            limit = Decimal(10) ** max_integer_digits
            if parsed >= limit:
                self._report(
                    Code.INVALID_NUMBER,
                    f"{column} が大きすぎます（整数部 {max_integer_digits} 桁まで）: {value!r}",
                    column,
                )
                return None
            if scale is not None:
                quantum = Decimal(1).scaleb(-scale)
                if parsed.quantize(quantum) >= limit:
                    self._report(
                        Code.INVALID_NUMBER,
                        f"{column} が大きすぎます（整数部 {max_integer_digits} 桁まで）: {value!r}",
                        column,
                    )
                    return None
        return parsed

    def latitude(self, value: str | None, column: str) -> float | None:
        parsed = self.number(value, column)
        if parsed is None:
            return None
        if not -90.0 <= parsed <= 90.0:
            self._report(Code.INVALID_LATITUDE, f"{column} が緯度の範囲外です: {parsed}", column)
            return None
        return parsed

    def longitude(self, value: str | None, column: str) -> float | None:
        parsed = self.number(value, column)
        if parsed is None:
            return None
        if not -180.0 <= parsed <= 180.0:
            self._report(Code.INVALID_LONGITUDE, f"{column} が経度の範囲外です: {parsed}", column)
            return None
        return parsed

    def time(self, value: str | None, column: str) -> int | None:
        """GTFS 時刻を秒へ。24 時間超も受ける。"""
        try:
            return parse_time(value)
        except GtfsTimeError:
            self._report(
                Code.INVALID_TIME,
                f"{column} が GTFS 時刻として解釈できません: {value!r}",
                column,
            )
            return None

    def date(self, value: str | None, column: str) -> date | None:
        try:
            return parse_date(value)
        except GtfsDateError as exc:
            self._report(Code.INVALID_DATE, f"{column}: {exc}", column)
            return None

    def enum(
        self, value: str | None, column: str, allowed: frozenset[int], *, default: int | None = None
    ) -> int | None:
        """列挙値。範囲外は指摘して None（または既定値）にする。"""
        if value is None:
            return default
        parsed = self.integer(value, column)
        if parsed is None:
            return default
        if parsed not in allowed:
            self._report(
                Code.INVALID_ENUM_VALUE,
                f"{column} に定義されていない値です: {parsed}"
                f"（許容: {', '.join(str(v) for v in sorted(allowed))}）",
                column,
            )
            return default
        return parsed

    def color(self, value: str | None, column: str) -> str | None:
        """6 桁の 16 進。先頭の # は許容して落とす。"""
        if value is None:
            return None
        candidate = value.lstrip("#").strip()
        if len(candidate) != 6 or not all(c in "0123456789abcdefABCDEF" for c in candidate):
            self._report(
                Code.INVALID_COLOR,
                f"{column} が 6 桁の 16 進表記ではありません: {value!r}",
                column,
            )
            return None
        return candidate

    def required(self, value: str | None, column: str) -> str | None:
        """必須列の欠落を記録する。値はそのまま返す。"""
        if value is None:
            self._report(Code.MISSING_REQUIRED_VALUE, f"{column} が空です。", column)
        return value
