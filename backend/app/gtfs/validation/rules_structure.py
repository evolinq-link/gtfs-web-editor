"""ファイルと列の必須区分の検査（設計書 A-5-5）。

**区分 → Severity の対応はプロファイルが決める。** 同じ `location_type` の欠落が
`gtfs_jp_4` では ERROR、`international` では指摘なしになる。ルール側で
Severity を決め打ちしない。
"""

from __future__ import annotations

from app.gtfs.spec import REQUIREMENT_SEVERITY, Requirement, Severity
from app.gtfs.validation.codes import Code
from app.gtfs.validation.context import ValidationContext

# 条件付必須・条件付禁止は個別ルール（rules_jp.py 等）で判定するため、
# ここでは「無条件に必須」だけを見る。
_FILE_CODES: dict[Requirement, Code] = {
    Requirement.REQUIRED: Code.MISSING_REQUIRED_FILE,
    Requirement.RECOMMENDED: Code.MISSING_RECOMMENDED_FILE,
}

_COLUMN_CODES: dict[Requirement, Code] = {
    Requirement.REQUIRED: Code.MISSING_REQUIRED_COLUMN,
    Requirement.RECOMMENDED: Code.MISSING_RECOMMENDED_COLUMN,
}

# GTFS-JP 4.0 の Flex 拡張ファイル。固定乗降場を持たないデマンド型交通のみの
# フィードでは stops.txt が不要（8.2）になる。
_FLEX_FILES = frozenset(
    {
        "location_groups.txt",
        "location_group_stops.txt",
        "booking_rules.txt",
        "locations.geojson",
    }
)


def _is_jp4_flex_only_without_stops(ctx: ValidationContext) -> bool:
    """GTFS-JP 4.0 の「固定乗降場を持たないデマンド型交通のみ」に該当するか。

    stops の行が無く、Flex ファイルが含まれることを判定材料にする。stop_id を
    参照する stop_times が残っていれば `UNRESOLVED_STOP_ID` が別途 ERROR になる。
    """
    if ctx.spec.profile != "gtfs_jp_4":
        return False
    if ctx.table_has_rows("stops"):
        return False
    return bool(_FLEX_FILES & ctx.present_files)


def _required_file_exempt(ctx: ValidationContext, filename: str) -> bool:
    """GTFS-JP 4.0 の条件付必須の例外で、必須ファイルの欠落を許すか。"""
    if ctx.spec.profile != "gtfs_jp_4":
        return False
    if filename == "stops.txt":
        return _is_jp4_flex_only_without_stops(ctx)
    if filename == "fare_attributes.txt":
        # fare_rules があるのに fare_attributes が無いのは「複雑な運賃のみ」では
        # なく単なる欠落なので、例外にしない。
        if "fare_rules.txt" in ctx.present_files or ctx.table_has_rows("fare_rules"):
            return False
        return ctx.fare_attributes_exempt
    return False


def check_required_files(ctx: ValidationContext) -> None:
    """必須・推奨ファイルの欠落。"""
    for file_spec in ctx.spec.files:
        code = _FILE_CODES.get(file_spec.requirement)
        if code is None:
            continue
        if file_spec.filename in ctx.present_files:
            continue
        if _required_file_exempt(ctx, file_spec.filename):
            continue

        severity = REQUIREMENT_SEVERITY[file_spec.requirement]
        if severity is None:
            continue

        ctx.collector.add(
            severity,
            code,
            f"{file_spec.filename}（{file_spec.label}）がありません。"
            f"この仕様では「{file_spec.requirement.value}」です。",
            filename=file_spec.filename,
        )


def check_required_columns(ctx: ValidationContext) -> None:
    """必須・推奨列の欠落。ファイルが存在する場合のみ検査する。

    **判定を Export に合わせる。** 出力は値を持つ列を書き出すので、取り込み時の
    ヘッダに無くても、画面で値を入れた列は出力に載る。ヘッダだけを見ると
    「設定したのに指摘が消えない」（消しようがない）状態になる。
    """
    for file_spec in ctx.spec.files:
        if file_spec.filename not in ctx.present_files:
            continue

        header = ctx.header_of(file_spec.filename)
        if not header:
            continue

        for field_spec in file_spec.fields:
            code = _COLUMN_CODES.get(field_spec.requirement)
            if code is None or field_spec.name in header:
                continue

            severity = REQUIREMENT_SEVERITY[field_spec.requirement]
            if severity is None:
                continue

            # ヘッダに無くても、値が入っていれば出力には載る
            if ctx.column_has_values(file_spec.table, field_spec):
                continue

            ctx.collector.add(
                severity,
                code,
                f"{file_spec.filename} に {field_spec.name}（{field_spec.label}）の列が"
                f"ありません。この仕様では「{field_spec.requirement.value}」です。",
                filename=file_spec.filename,
                column_name=field_spec.name,
            )


def check_unnecessary_columns(ctx: ValidationContext) -> None:
    """「不要」区分の列が設定されている場合（設計書 A-5-5）。

    値は破棄せず保持したうえで INFO を出す（要件6）。GTFS-JP では
    `tts_stop_name` / `stop_timezone` / `default_lang` がこれに当たる。
    """
    for file_spec in ctx.spec.files:
        if file_spec.filename not in ctx.present_files:
            continue

        header = ctx.header_of(file_spec.filename)
        for field_spec in file_spec.fields:
            if field_spec.requirement is not Requirement.NOT_NEEDED:
                continue
            if field_spec.name not in header:
                continue

            ctx.collector.info(
                Code.JP_UNNECESSARY_FIELD,
                f"{file_spec.filename} の {field_spec.name}（{field_spec.label}）は"
                "この仕様では設定不要です。値は保持しています。",
                filename=file_spec.filename,
                column_name=field_spec.name,
            )


def check_empty_files(ctx: ValidationContext) -> None:
    """ヘッダだけでデータ行が無いファイル。"""
    for filename, meta in ctx.file_metas.items():
        if meta.row_count > 0:
            continue

        file_spec = ctx.spec.get_file(filename)
        # **台帳ではなく DB を見る。** 取り込み後に画面から行を足した場合、
        # 台帳の行数は 0 のままで「データ行がありません」が消えない
        if file_spec is not None and ctx.table_has_rows(file_spec.table):
            continue
        label = f"（{file_spec.label}）" if file_spec else ""
        required_exempt = file_spec is not None and _required_file_exempt(ctx, file_spec.filename)
        severity = (
            Severity.ERROR
            if file_spec and file_spec.requirement is Requirement.REQUIRED and not required_exempt
            else Severity.WARNING
        )
        ctx.collector.add(
            severity,
            Code.EMPTY_FILE,
            f"{filename}{label} にデータ行がありません。",
            filename=filename,
        )


def check_unknown_files(ctx: ValidationContext) -> None:
    """仕様に無いファイル（Tier D）。

    原本のまま保持して出力に同梱するため、失われはしない（設計書 D-15）。
    ただし参照整合性を検査していないことは明示する。
    """
    unknown = sorted(ctx.present_files - ctx.spec.known_filenames())
    if not unknown:
        return

    flex_files = {
        "location_groups.txt",
        "location_group_stops.txt",
        "booking_rules.txt",
        "locations.geojson",
    }
    flex_present = sorted(set(unknown) & flex_files)

    if flex_present:
        ctx.collector.warning(
            Code.FLEX_NOT_VALIDATED,
            "Flex 拡張のファイルが含まれています（"
            + "・".join(flex_present)
            + "）。原本を保持して出力しますが、参照整合性は検査していません。",
        )

    others = sorted(set(unknown) - flex_files)
    for filename in others:
        ctx.collector.info(
            Code.PASSTHROUGH_FILE_PRESENT,
            f"{filename} は仕様に無いファイルです。原本のまま出力に同梱します。",
            filename=filename,
        )


RULES = (
    check_required_files,
    check_required_columns,
    check_unnecessary_columns,
    check_empty_files,
    check_unknown_files,
)
