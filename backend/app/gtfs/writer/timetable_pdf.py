"""バス停時刻表・マイ時刻表の PDF 化。

**HTML/CSS 経由の変換（WeasyPrint 等）を使わない。** Pango/Cairo など重い
system 依存を Docker イメージへ持ち込まずに済むよう、表組みだけなら純
Python で完結する reportlab を選ぶ（`backend/Dockerfile` 参照）。

日本語は reportlab の標準フォントに無いため、IPA フォント（`fonts-ipaexfont-
gothic`）を明示的に登録して使う。フォントが無い環境（コンテナ外の単体実行等）
では、利用者に分かる形で失敗させる（文字化けした PDF を黙って返さない）。
"""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.errors import AppError
from app.services.timetable_service import RouteDirectionGroup, StopTimetable, period_label

_FONT_NAME = "IPAexGothic"
_FONT_CANDIDATES = (
    Path("/usr/share/fonts/opentype/ipaexfont-gothic/ipaexg.ttf"),
    Path("/usr/share/fonts/truetype/ipaexfont-gothic/ipaexg.ttf"),
)
_registered = False


class PdfFontMissingError(AppError):
    """PDF 生成用の日本語フォントが見つからない。

    **文字化けした PDF を黙って返さない。** 環境構築の不備を明確な失敗にする。
    """

    code = "PDF_FONT_MISSING"
    http_status = 500
    message = "PDF 生成に必要なフォントが見つかりません。サーバの設定を確認してください。"


def _ensure_font_registered() -> None:
    global _registered
    if _registered:
        return
    for candidate in _FONT_CANDIDATES:
        if candidate.exists():
            pdfmetrics.registerFont(TTFont(_FONT_NAME, str(candidate)))
            _registered = True
            return
    raise PdfFontMissingError(
        details={"searched": [str(item) for item in _FONT_CANDIDATES]},
    )


def _styles() -> dict[str, ParagraphStyle]:
    return {
        "title": ParagraphStyle(
            "title", fontName=_FONT_NAME, fontSize=14, leading=18, spaceAfter=4
        ),
        "subtitle": ParagraphStyle(
            "subtitle", fontName=_FONT_NAME, fontSize=10, leading=13, textColor=colors.grey
        ),
        "heading": ParagraphStyle(
            "heading", fontName=_FONT_NAME, fontSize=11, leading=14, spaceBefore=8, spaceAfter=2
        ),
        "label": ParagraphStyle("label", fontName=_FONT_NAME, fontSize=9, leading=12),
        "note": ParagraphStyle(
            "note", fontName=_FONT_NAME, fontSize=8, leading=11, textColor=colors.grey
        ),
    }


def _paragraph(text: str, style: ParagraphStyle) -> Paragraph:
    """データ由来の文字列を reportlab のマークアップとして解釈させない。"""
    return Paragraph(xml_escape(text), style)


def _format_date(value: date | None) -> str:
    return value.strftime("%Y/%m/%d") if value else "未設定"


def _draw_header_dates(
    canvas: Any, doc: Any, *, generated_on: date, revision_label: str | None
) -> None:
    """右上に出力日・改正日を刷る。

    バス停ポールに貼る掲示物では「いつ出力したか」「いつの改正内容か」を
    右上に添えるのが慣習である。**改正日は `feed_info.txt` の `feed_version`
    をそのまま出す。** 日付とは限らない自由入力（「2026年4月ダイヤ改正」の
    ように事業者が運用することが多い）なので、日付として解釈・整形しない。
    """
    canvas.saveState()
    canvas.setFont(_FONT_NAME, 8)
    canvas.setFillColor(colors.grey)
    right_x = A4[0] - 15 * mm
    top_y = A4[1] - 10 * mm
    canvas.drawRightString(right_x, top_y, f"出力日: {_format_date(generated_on)}")
    canvas.drawRightString(right_x, top_y - 10, f"改正日: {revision_label or '未設定'}")
    canvas.restoreState()


def _group_heading(group: RouteDirectionGroup) -> str:
    name = group.route_display_name or "（路線不明）"
    parts = [name]
    if group.headsign:
        parts.append(f"→ {group.headsign}")
    return "　".join(parts)


def _group_flowables(group: RouteDirectionGroup, styles: dict[str, ParagraphStyle]) -> list[object]:
    flow: list[object] = [_paragraph(_group_heading(group), styles["heading"])]

    for pattern in group.day_patterns:
        flow.append(_paragraph(pattern.label, styles["label"]))
        data = [["時", "分"]]
        for block in pattern.hours:
            minutes = " ".join(f"{d.minute:02d}{d.note_symbol or ''}" for d in block.departures)
            data.append([str(block.hour), minutes])

        table = Table(data, colWidths=[14 * mm, 160 * mm], hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), _FONT_NAME),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]
            )
        )
        flow.append(table)
        for period in pattern.headways:
            flow.append(_paragraph(f"間隔運行 {period_label(period)}", styles["note"]))
        flow.append(Spacer(1, 4))

    if group.notes:
        for note in group.notes:
            flow.append(_paragraph(f"{note.symbol} {note.text}", styles["note"]))

    flow.append(Spacer(1, 6))
    return flow


def render_stop_timetable_pdf(
    timetable: StopTimetable, *, generated_on: date, revision_label: str | None
) -> bytes:
    """1 停留所ぶんの時刻表 PDF。"""
    _ensure_font_registered()
    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
    )

    story: list[object] = [
        _paragraph(timetable.stop_name or timetable.stop_id, styles["title"]),
        _paragraph("バス停時刻表", styles["subtitle"]),
        Spacer(1, 8),
    ]
    if not timetable.groups:
        story.append(_paragraph("この停留所を通る便がありません。", styles["label"]))
    for group in timetable.groups:
        story.extend(_group_flowables(group, styles))

    def _on_page(canvas: Any, current_doc: Any) -> None:
        _draw_header_dates(
            canvas, current_doc, generated_on=generated_on, revision_label=revision_label
        )

    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)
    return buffer.getvalue()


class MyTimetableItem:
    """マイ時刻表の 1 区画（停留所名 + 選ばれた系統・方向）。"""

    __slots__ = ("group", "stop_name")

    def __init__(self, stop_name: str, group: RouteDirectionGroup) -> None:
        self.stop_name = stop_name
        self.group = group


def render_my_timetable_pdf(
    title: str,
    items: list[MyTimetableItem],
    *,
    generated_on: date,
    revision_label: str | None,
) -> bytes:
    """複数の停留所・系統をまとめた「マイ時刻表」PDF。"""
    _ensure_font_registered()
    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
    )

    story: list[object] = [
        _paragraph(title, styles["title"]),
        _paragraph("マイ時刻表", styles["subtitle"]),
        Spacer(1, 8),
    ]
    for item in items:
        story.append(_paragraph(item.stop_name, styles["label"]))
        story.extend(_group_flowables(item.group, styles))

    if not items:
        story.append(_paragraph("停留所が選ばれていません。", styles["label"]))

    def _on_page(canvas: Any, current_doc: Any) -> None:
        _draw_header_dates(
            canvas, current_doc, generated_on=generated_on, revision_label=revision_label
        )

    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)
    return buffer.getvalue()


__all__ = [
    "MyTimetableItem",
    "PdfFontMissingError",
    "render_my_timetable_pdf",
    "render_stop_timetable_pdf",
]
