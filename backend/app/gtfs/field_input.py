"""API 入力の列値を spec に従って検証・変換する（API 設計 6-1）。

Import 側の `ValueParser`（`app/gtfs/loader/values.py`）とは目的が違う。

  - Import  … 壊れた値でも**行を捨てず**、指摘として記録して読み進める（要件12）
  - ここ    … 壊れた値は**その場で 422 にして書かせない**

同じ変換規則を 2 つ書いているのではなく、**同じ規則に対する 2 つの方針**である。
取り込みは「読めるだけ読む」、編集は「壊れた値を入れさせない」。
"""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.errors import ValidationError
from app.gtfs.gtfs_time import GtfsDateError, GtfsTimeError, parse_date, parse_time
from app.gtfs.numeric import MAX_CURRENCY_AMOUNT, is_valid_currency_amount
from app.gtfs.spec.types import FieldSpec, FieldType, FileSpec, Requirement
from app.gtfs.tables import TableInfo, all_references

# 参照列の内部 pk を直接指定する接尾辞（API 設計 6-1）
PK_SUFFIX = "_pk"


def _fail(column: str, message: str, **details: Any) -> ValidationError:
    return ValidationError(message, details={"field": column, **details})


def _as_text(column: str, value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, int | float):
        # JSON の数値を ID として渡してくる利用者がいる。文字列として受ける
        return str(value)
    raise _fail(column, f"{column} は文字列で指定してください。")


def _as_int(column: str, value: Any) -> int:
    if isinstance(value, bool):
        raise _fail(column, f"{column} は整数で指定してください。")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return int(value.strip())
        except ValueError as exc:
            raise _fail(column, f"{column} は整数で指定してください。", value=value) from exc
    raise _fail(column, f"{column} は整数で指定してください。", value=value)


def _as_float(column: str, value: Any) -> float:
    if isinstance(value, bool):
        raise _fail(column, f"{column} は数値で指定してください。")
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str) and value.strip():
        try:
            number = float(value.strip())
        except ValueError as exc:
            raise _fail(column, f"{column} は数値で指定してください。", value=value) from exc
    else:
        raise _fail(column, f"{column} は数値で指定してください。", value=value)
    if not math.isfinite(number):
        raise _fail(column, f"{column} は有限の数値で指定してください。", value=value)
    return number


def _check_range(spec: FieldSpec, column: str, value: float | Decimal) -> None:
    if spec.min_value is not None and value < spec.min_value:
        raise _fail(
            column,
            f"{column} は {spec.min_value} 以上で指定してください（指定: {value}）。",
            min=spec.min_value,
            value=value,
        )
    if spec.max_value is not None and value > spec.max_value:
        raise _fail(
            column,
            f"{column} は {spec.max_value} 以下で指定してください（指定: {value}）。",
            max=spec.max_value,
            value=value,
        )


def coerce_value(spec: FieldSpec, column: str, value: Any) -> Any:
    """1 つの列値を DB へ書ける形へ変換する。

    **GTFS 時刻は秒の整数へ、日付は DATE へ変換する**（設計書 D-1 原則3）。
    ここを通さずに文字列を書き込むと、24 時間超時刻が壊れる。
    """
    if value is None:
        return None

    # 空文字は「値なし」として扱う（API 設計 1-10）。GTFS では空欄と
    # 列が無いことがどちらも値なしを意味するため、区別しない。
    if isinstance(value, str) and value.strip() == "":
        return None

    match spec.type:
        case FieldType.INTEGER:
            result = _as_int(column, value)
            _check_range(spec, column, result)
            return result

        case FieldType.ENUM:
            result = _as_int(column, value)
            allowed = {item.value for item in spec.enum_values}
            # 列挙値の定義が無い列（真偽相当）は範囲検査だけ行う
            if allowed and result not in allowed:
                raise _fail(
                    column,
                    f"{column} に定義されていない値です: {result}",
                    value=result,
                    allowed=sorted(str(item) for item in allowed),
                )
            return result

        case FieldType.FLOAT | FieldType.LATITUDE | FieldType.LONGITUDE:
            number = _as_float(column, value)
            _check_range(spec, column, number)
            return number

        case FieldType.CURRENCY_AMOUNT:
            try:
                amount = Decimal(str(value))
            except (InvalidOperation, ValueError) as exc:
                raise _fail(column, f"{column} は金額で指定してください。", value=value) from exc
            if not amount.is_finite():
                raise _fail(column, f"{column} は有限の数値で指定してください。", value=value)
            _check_range(spec, column, amount)
            if not is_valid_currency_amount(amount):
                raise _fail(
                    column,
                    f"{column} は {MAX_CURRENCY_AMOUNT} 未満で指定してください。",
                    value=value,
                )
            return amount

        case FieldType.TIME:
            text = _as_text(column, value)
            try:
                return parse_time(text)
            except GtfsTimeError as exc:
                raise _fail(
                    column,
                    f"{column} は HH:MM:SS で指定してください（24 時間超も可）。",
                    value=value,
                ) from exc

        case FieldType.DATE:
            if isinstance(value, date):
                return value
            text = _as_text(column, value)
            try:
                return parse_date(text)
            except GtfsDateError as exc:
                raise _fail(
                    column, f"{column} は YYYYMMDD で指定してください。", value=value
                ) from exc

        case FieldType.COLOR:
            text = _as_text(column, value).lstrip("#").strip()
            if len(text) != 6 or any(char not in "0123456789abcdefABCDEF" for char in text):
                raise _fail(column, f"{column} は 6 桁の 16 進数で指定してください。", value=value)
            return text.upper()

        case _:
            text = _as_text(column, value)
            if spec.max_length is not None and len(text) > spec.max_length:
                raise _fail(
                    column,
                    f"{column} は {spec.max_length} 文字以内で指定してください。",
                    max_length=spec.max_length,
                )
            return text


def resolve_input(
    info: TableInfo,
    file_spec: FileSpec,
    payload: dict[str, Any],
    *,
    partial: bool,
) -> dict[str, Any]:
    """API の入力を「モデル属性 → 値」へ変換する。

    受け付ける形（API 設計 6-1）:

      - spec の列名（`stop_name`）… そのまま
      - 参照列は **`<列名>_pk`**（`parent_station_pk`）… 内部 FK を直接指定する。
        展開形（`parent_station`）を書き戻す形は受けない。読み取り用の表現を
        そのまま送れる API は「どちらが正か」を曖昧にする
      - `extra_fields` … 未知列の保持（要件6）

    `partial=False`（新規作成）では必須列の欠落を 422 にする。
    **必須区分はプロファイル依存**なので、判定は spec に委ねる（設計書 A-5-5）。
    """
    fields = file_spec.field_map()
    # **親テーブルへの参照も含める**（`calendar.service_id` / `stop_times.trip_id`）。
    # 含めないと GTFS ID の文字列が内部 FK（bigint）へそのまま渡り、
    # 「invalid input syntax for type bigint」で 500 になる（tables.all_references）
    references = all_references(info)
    reference_by_field = {item.field: item for item in references}
    # 参照列は `<field>_pk` で受ける
    pk_aliases = {f"{item.field}{PK_SUFFIX}": item for item in references}

    values: dict[str, Any] = {}
    unknown: list[str] = []

    for key, raw in payload.items():
        # 制御用の項目は列ではない
        if key in ("version", "cascade", "extra_fields"):
            continue

        if key in pk_aliases:
            reference = pk_aliases[key]
            values[reference.attr] = None if raw is None else _as_int(key, raw)
            continue

        if key in reference_by_field:
            raise _fail(
                key,
                f"{key} は参照の展開形なので更新できません。{key}{PK_SUFFIX} で指定してください。",
                use=f"{key}{PK_SUFFIX}",
            )

        spec = fields.get(key)
        if spec is None:
            unknown.append(key)
            continue

        if not spec.editable:
            raise _fail(key, f"{key} は編集できません。")

        values[spec.model_attr or key] = coerce_value(spec, key, raw)

    if unknown:
        raise ValidationError(
            f"このテーブルに無い列です: {', '.join(sorted(unknown))}",
            details={
                "unknown_columns": sorted(unknown),
                "hint": "仕様に無い列は extra_fields に入れてください。",
            },
        )

    if "extra_fields" in payload:
        extra = payload["extra_fields"]
        if extra is not None and not isinstance(extra, dict):
            raise _fail("extra_fields", "extra_fields はオブジェクトで指定してください。")
        values["extra_fields"] = extra or {}

    if not partial:
        # **`editable=False` の必須列は求めない。** 利用者が入力できない列
        # （`services.source` のような派生値）を必須にすると、その表は
        # どうやっても作れなくなる。値は Service 層が埋める
        missing = [
            spec.name
            for spec in file_spec.fields
            if spec.requirement is Requirement.REQUIRED
            and spec.editable
            and (spec.model_attr or spec.name) not in values
            and f"{spec.name}{PK_SUFFIX}" not in payload
        ]
        if missing:
            raise ValidationError(
                f"必須の列が指定されていません: {', '.join(missing)}",
                details={"missing_columns": missing, "profile": file_spec.filename},
            )

    if not values:
        raise ValidationError("更新する項目がありません。")

    return values


__all__ = ["PK_SUFFIX", "coerce_value", "resolve_input"]
