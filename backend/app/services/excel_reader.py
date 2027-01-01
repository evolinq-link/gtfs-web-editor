"""Excel（.xlsx）取り込みの共通読み取りと上限検査。"""

from __future__ import annotations

import io
import zipfile
from typing import Any

from openpyxl import load_workbook

from app.errors import ValidationError

MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_SCAN_ROWS = 10_000
MAX_COLUMNS = 256


def _check_uncompressed_size(content: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            total = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile as exc:
        raise ValidationError(
            "Excel ファイルとして読めませんでした（.xlsx 形式か確かめてください）。",
            details={"field": "file"},
        ) from exc
    if total > MAX_UNCOMPRESSED_BYTES:
        raise ValidationError(
            f"Excel ファイルの展開後のサイズが上限"
            f"（{MAX_UNCOMPRESSED_BYTES // (1024 * 1024)}MB）を超えています。",
            details={
                "field": "file",
                "limit_bytes": MAX_UNCOMPRESSED_BYTES,
                "actual_bytes": total,
            },
        )


def read_excel_rows(
    content: bytes,
    *,
    max_data_rows: int,
) -> list[tuple[int, tuple[Any, ...]]]:
    """先頭の非空行をヘッダとして読み、実際の Excel 行番号付きで返す。"""
    _check_uncompressed_size(content)
    try:
        workbook = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception as exc:
        raise ValidationError(
            "Excel ファイルとして読めませんでした（.xlsx 形式か確かめてください）。",
            details={"field": "file"},
        ) from exc

    try:
        try:
            sheet = workbook.worksheets[0]
        except IndexError as exc:
            raise ValidationError(
                "表として読めませんでした（シートがありません）。", details={"field": "file"}
            ) from exc

        max_column = getattr(sheet, "max_column", None)
        if isinstance(max_column, int) and max_column > MAX_COLUMNS:
            raise ValidationError(
                f"列が多すぎます（上限 {MAX_COLUMNS} 列）。",
                details={"field": "file", "limit": MAX_COLUMNS, "columns": max_column},
            )

        rows: list[tuple[int, tuple[Any, ...]]] = []
        scanned = 0
        data_rows = 0
        for row_number, raw_row in enumerate(
            sheet.iter_rows(max_col=MAX_COLUMNS + 1, values_only=True), start=1
        ):
            scanned += 1
            if scanned > MAX_SCAN_ROWS:
                raise ValidationError(
                    f"シートの走査行数が多すぎます（上限 {MAX_SCAN_ROWS} 行）。",
                    details={"field": "file", "limit": MAX_SCAN_ROWS},
                )
            if len(raw_row) > MAX_COLUMNS and any(
                cell not in (None, "") for cell in raw_row[MAX_COLUMNS:]
            ):
                raise ValidationError(
                    f"列が多すぎます（上限 {MAX_COLUMNS} 列）。",
                    details={"field": "file", "limit": MAX_COLUMNS},
                )
            cells = list(raw_row)
            while cells and cells[-1] in (None, ""):
                cells.pop()
            if not cells:
                continue
            if rows:
                data_rows += 1
                if data_rows > max_data_rows:
                    raise ValidationError(
                        f"行が多すぎます（{max_data_rows} 行まで）。",
                        details={"field": "file", "limit": max_data_rows, "rows": data_rows},
                    )
            rows.append((row_number, tuple(cells)))
        return rows
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(
            "Excel ファイルとして読めませんでした（.xlsx 形式か確かめてください）。",
            details={"field": "file"},
        ) from exc
    finally:
        workbook.close()


__all__ = [
    "MAX_COLUMNS",
    "MAX_SCAN_ROWS",
    "MAX_UNCOMPRESSED_BYTES",
    "read_excel_rows",
]
