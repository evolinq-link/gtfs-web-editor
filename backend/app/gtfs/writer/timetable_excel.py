"""バス停時刻表・マイ時刻表の Excel 化（PDF と並ぶ配布形式）。

掲示物としての PDF に対し、事業者側で表計算ソフトから編集・二次利用したい
という要望に応える。`fare_excel_service.py` と同じ openpyxl の薄い直書き
パターンを踏襲し、見せ方(グループ→運行日パターン→時間帯)は PDF 側
（`timetable_pdf.py`）とそろえる。
"""

from __future__ import annotations

import io
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from app.gtfs.writer.excel import write_cell
from app.gtfs.writer.timetable_pdf import MyTimetableItem
from app.services.timetable_service import RouteDirectionGroup, StopTimetable, period_label

_TITLE_FONT = Font(bold=True, size=14)
_SUBTITLE_FONT = Font(color="808080")
_HEADING_FONT = Font(bold=True, size=11)
_LABEL_FONT = Font(size=9)
_NOTE_FONT = Font(color="808080", size=9)


def _format_date(value: date | None) -> str:
    return value.strftime("%Y/%m/%d") if value else "未設定"


def _group_heading(group: RouteDirectionGroup) -> str:
    name = group.route_display_name or "（路線不明）"
    return f"{name}　→ {group.headsign}" if group.headsign else name


def _write_group(sheet: Worksheet, row: int, group: RouteDirectionGroup) -> int:
    write_cell(sheet, row, 1, _group_heading(group)).font = _HEADING_FONT
    row += 1

    for pattern in group.day_patterns:
        write_cell(sheet, row, 1, pattern.label).font = _LABEL_FONT
        row += 1
        write_cell(sheet, row, 1, "時").font = _LABEL_FONT
        write_cell(sheet, row, 2, "分").font = _LABEL_FONT
        row += 1
        for block in pattern.hours:
            minutes = " ".join(f"{d.minute:02d}{d.note_symbol or ''}" for d in block.departures)
            write_cell(sheet, row, 1, block.hour)
            write_cell(sheet, row, 2, minutes)
            row += 1
        for period in pattern.headways:
            write_cell(sheet, row, 1, "間隔運行")
            write_cell(sheet, row, 2, period_label(period))
            row += 1
        row += 1  # 区切り

    for note in group.notes:
        write_cell(sheet, row, 1, f"{note.symbol} {note.text}").font = _NOTE_FONT
        row += 1

    return row + 1


def _write_header(
    sheet: Worksheet,
    title: str,
    subtitle: str,
    *,
    generated_on: date,
    revision_label: str | None,
) -> int:
    write_cell(sheet, 1, 1, title).font = _TITLE_FONT
    write_cell(sheet, 2, 1, subtitle).font = _SUBTITLE_FONT
    write_cell(
        sheet,
        3,
        1,
        f"出力日: {_format_date(generated_on)}　改正日: {revision_label or '未設定'}",
    ).font = _SUBTITLE_FONT
    return 5


def _new_sheet(workbook: Workbook, sheet_title: str) -> Worksheet:
    sheet = workbook.active
    assert sheet is not None
    sheet.title = sheet_title
    sheet.column_dimensions["A"].width = 24
    sheet.column_dimensions["B"].width = 60
    return sheet


def render_stop_timetable_excel(
    timetable: StopTimetable, *, generated_on: date, revision_label: str | None
) -> bytes:
    """1 停留所ぶんの時刻表 Excel。"""
    workbook = Workbook()
    sheet = _new_sheet(workbook, "バス停時刻表")
    row = _write_header(
        sheet,
        timetable.stop_name or timetable.stop_id,
        "バス停時刻表",
        generated_on=generated_on,
        revision_label=revision_label,
    )

    if not timetable.groups:
        write_cell(sheet, row, 1, "この停留所を通る便がありません。")
    for group in timetable.groups:
        row = _write_group(sheet, row, group)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def render_my_timetable_excel(
    title: str,
    items: list[MyTimetableItem],
    *,
    generated_on: date,
    revision_label: str | None,
) -> bytes:
    """複数の停留所・系統をまとめた「マイ時刻表」Excel。"""
    workbook = Workbook()
    sheet = _new_sheet(workbook, "マイ時刻表")
    row = _write_header(
        sheet, title, "マイ時刻表", generated_on=generated_on, revision_label=revision_label
    )

    if not items:
        write_cell(sheet, row, 1, "停留所が選ばれていません。")
    for item in items:
        write_cell(sheet, row, 1, item.stop_name).font = _HEADING_FONT
        row += 1
        row = _write_group(sheet, row, item.group)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


__all__ = ["render_my_timetable_excel", "render_stop_timetable_excel"]
