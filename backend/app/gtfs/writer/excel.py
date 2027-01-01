"""Excel セル書き込みの共通処理。"""

from __future__ import annotations

from typing import Any, cast

from openpyxl.cell.cell import Cell
from openpyxl.worksheet.worksheet import Worksheet


def write_cell(sheet: Worksheet, row: int, column: int, value: Any) -> Cell:
    """文字列セルを数式として解釈されないよう明示的に文字列型で書く。"""
    cell = cast(Cell, sheet.cell(row=row, column=column, value=value))
    if isinstance(value, str):
        cell.data_type = "s"
    return cell


__all__ = ["write_cell"]
