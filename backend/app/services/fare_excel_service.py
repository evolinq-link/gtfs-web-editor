"""路線ごとの運賃表を Excel で出し入れする（貼り付け取り込みに代わる導線）。

見出しは**停留所そのもの**（停車順）。紙の運賃表の「同額の停留所グループ」を
読む旧 `fare_table_service` の貼り付け取り込みとは違い、Excel は列・行を自由に
増減できるので、まとめ方は利用者が列を隣接させて表現すればよく、サーバ側で
見出しを分解する必要がない。

ゾーンは `_apply_per_stop`（対キロ制の距離帯と同じ考え方）を踏襲し、**停留所
ごとに自分の停留所コードをゾーンにする**（人はゾーンを管理しない）。

**表の規模はゾーン運賃表の画面と同じ上限（`MATRIX_ZONE_LIMIT`）で切る。** それ
より多い停留所では `route_fares` の一覧が上限（`ROUTE_FARE_LIST_LIMIT`）で
切り詰められることがあり、Export した表が実際の運賃をすべて含む保証がなくなる
（黙って一部だけ取り込み直すと、切り詰められた分の運賃が消える）。
"""

from __future__ import annotations

import io
import math
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.errors import ValidationError
from app.gtfs.numeric import MAX_CURRENCY_AMOUNT, is_valid_currency_amount
from app.gtfs.writer.excel import write_cell
from app.models.dataset import Dataset
from app.models.user import User
from app.services import excel_reader, fare_service

SHEET_TITLE = "運賃表"

# ゾーン運賃表の画面が編集できる規模と揃える（`fare_service.MATRIX_ZONE_LIMIT`）。
# これを超えると `route_fares` の一覧が上限で切り詰められ、Export した表が
# 実際の運賃をすべて含む保証がなくなる。
MAX_STOPS = fare_service.MATRIX_ZONE_LIMIT

# 貼り付け取り込みと同じ、金額として読めない見出し記号（空欄・斜線・ダッシュ）
BLANK_VALUES = {"", "-", "‐", "―", "—", "–", "ー", "/", "／", "×", "x"}

# .xlsx は zip 圧縮されている。展開後のサイズではなく、届いたファイルの
# バイト数で先に切る（40 停留所の表で数百 KB を超えることはまず無い）
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def _normalize(text: str) -> str:
    """突き合わせ用に文字を寄せる（`fare_table_service._normalize` と同じ）。"""
    value = unicodedata.normalize("NFKC", text).strip()
    value = value.replace("（", "(").replace("）", ")")
    return re.sub(r"[\s　()（）・･,、.．\-‐―ー]", "", value)


def _price(cell: Any) -> Decimal | None:
    """マスの値を金額にする。空欄は None。読めなければ例外。"""
    if cell is None:
        return None
    if isinstance(cell, int | float):
        if not math.isfinite(float(cell)) or cell < 0:
            raise ValueError(cell)
        value = Decimal(str(cell))
    else:
        text = unicodedata.normalize("NFKC", str(cell)).strip().replace(",", "").replace("円", "")
        if text in BLANK_VALUES:
            return None
        try:
            value = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(cell) from exc
    if not value.is_finite() or value < 0:
        raise ValueError(cell)
    if not is_valid_currency_amount(value):
        raise ValueError(f"{cell} は {MAX_CURRENCY_AMOUNT} 未満で指定してください。")
    return value


def export_workbook(session: Session, dataset: Dataset, *, route_pk: int) -> bytes:
    """路線の停留所×停留所の表を Excel にする（いまの運賃を埋めて出す）。"""
    route = fare_service.route_zone_stops(session, dataset, route_pk=route_pk)
    stops = route["stops"]
    if not stops:
        raise ValidationError(
            "この路線には停留所がありません（便が無い路線です）。", details={"route_pk": route_pk}
        )
    if len(stops) > MAX_STOPS:
        raise ValidationError(
            f"この路線は停留所が {len(stops)} 件あり、Excel の表（{MAX_STOPS} 件まで）では"
            "扱えません。ゾーン制の画面でいくつかの停留所をまとめてから使ってください。",
            details={"route_pk": route_pk, "count": len(stops)},
        )

    fares = fare_service.route_fares(session, dataset, route_pk=route_pk)
    # 停留所名は重複し得るので、金額は stop_id の組で引く
    prices = {
        (entry["origin_id"], entry["destination_id"]): entry["price"]
        for entry in fares["entries"]
        if entry["origin_id"] and entry["destination_id"]
    }

    name_counts: dict[str, int] = {}
    for stop in stops:
        if stop["stop_name"]:
            key = _normalize(str(stop["stop_name"]))
            name_counts[key] = name_counts.get(key, 0) + 1

    labels: list[str] = []
    for stop in stops:
        stop_name = str(stop["stop_name"]) if stop["stop_name"] else ""
        stop_id = str(stop["stop_id"])
        if not stop_name:
            labels.append(stop_id)
        elif name_counts.get(_normalize(stop_name), 0) > 1:
            # 同名停留所は stop_id を添えて見出しを一意にする
            labels.append(f"{stop_name}（{stop_id}）")
        else:
            labels.append(stop_name)

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = SHEET_TITLE
    # 見出し行・見出し列を固定する（40×40 でもスクロールしながら見出しが見える）
    sheet.freeze_panes = "B2"

    stop_ids = [str(stop["stop_id"]) for stop in stops]
    for col, label in enumerate(labels, start=2):
        write_cell(sheet, 1, col, label)
    for row, origin_label in enumerate(labels, start=2):
        write_cell(sheet, row, 1, origin_label)
        for col in range(2, len(labels) + 2):
            price = prices.get((stop_ids[row - 2], stop_ids[col - 2]))
            if price is not None:
                sheet.cell(row=row, column=col, value=float(price))

    for col in range(1, len(labels) + 2):
        sheet.column_dimensions[get_column_letter(col)].width = 14

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _read_grid(
    content: bytes,
) -> tuple[list[str], list[str], list[tuple[Any, ...]], list[int]]:
    """アップロードされた Excel を（列見出し、行見出し、マス、行番号）に分ける。"""
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValidationError(
            f"ファイルが大きすぎます（{MAX_UPLOAD_BYTES // (1024 * 1024)}MB まで）。",
            details={"field": "file", "bytes": len(content)},
        )
    rows = excel_reader.read_excel_rows(content, max_data_rows=MAX_STOPS)
    if len(rows) < 2:
        raise ValidationError(
            "表として読めませんでした（2 行以上必要です）。",
            details={"field": "file", "rows": len(rows)},
        )

    _, header_row = rows[0]
    columns = [str(cell).strip() if cell is not None else "" for cell in header_row[1:]]
    row_headers: list[str] = []
    cells: list[tuple[Any, ...]] = []
    row_numbers: list[int] = []
    for row_number, row in rows[1:]:
        row_headers.append(str(row[0]).strip() if row and row[0] is not None else "")
        cells.append(row[1:])
        row_numbers.append(row_number)

    if len(columns) > MAX_STOPS or len(row_headers) > MAX_STOPS:
        raise ValidationError(
            f"見出しが多すぎます（{MAX_STOPS} まで）。",
            details={"field": "file", "columns": len(columns), "rows": len(row_headers)},
        )
    return columns, row_headers, cells, row_numbers


def preview(session: Session, dataset: Dataset, *, route_pk: int, content: bytes) -> dict[str, Any]:
    """アップロードした Excel を読み、停留所と突き合わせた結果を返す（書き込まない）。"""
    route = fare_service.route_zone_stops(session, dataset, route_pk=route_pk)
    stops = route["stops"]
    if len(stops) > MAX_STOPS:
        raise ValidationError(
            f"この路線は停留所が {len(stops)} 件あり、Excel の表（{MAX_STOPS} 件まで）では"
            "扱えません。ゾーン制の画面でいくつかの停留所をまとめてから使ってください。",
            details={"route_pk": route_pk, "count": len(stops)},
        )

    by_name: dict[str, list[dict[str, Any]]] = {}
    by_id: dict[str, dict[str, Any]] = {}
    for stop in stops:
        stop_name = str(stop["stop_name"] or "")
        if stop_name:
            by_name.setdefault(_normalize(stop_name), []).append(stop)
        by_id[_normalize(str(stop["stop_id"]))] = stop

    columns, row_headers, cells, row_numbers = _read_grid(content)

    warnings: list[str] = []
    unmatched: list[str] = []
    entries: list[dict[str, str]] = []
    matched_pks: set[int] = set()
    ambiguous_labels: set[str] = set()

    def resolve_label(label: str) -> dict[str, Any] | None:
        """見出しを停留所に解決する。同名なら stop_id の明示を求める。"""
        normalized = _normalize(label)
        if normalized in by_id:
            return by_id[normalized]
        candidates = by_name.get(normalized, [])
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            if label not in ambiguous_labels:
                ambiguous_labels.add(label)
                warnings.append(
                    f"見出し「{label}」は同じ名前の停留所が複数あるため判断できません。"
                    "stop_id を指定してください。"
                )
            return None
        # Export は同名停留所を「名前（stop_id）」で出す
        match = re.match(r"^(.*?)[（(]([^（）()]+)[）)]\s*$", label)
        if match:
            stop = by_id.get(_normalize(match.group(2)))
            if stop is not None and _normalize(str(stop["stop_name"] or "")) == _normalize(
                match.group(1)
            ):
                return stop
        return None

    for row_index, row_label in enumerate(row_headers):
        if not row_label:
            warnings.append(f"{row_numbers[row_index]} 行目の見出しが空です。")
            continue
        origin = resolve_label(row_label)
        if origin is None:
            if row_label not in unmatched and row_label not in ambiguous_labels:
                unmatched.append(row_label)
            continue
        matched_pks.add(int(origin["pk"]))

        for column_index, column_label in enumerate(columns):
            if not column_label:
                continue
            destination = resolve_label(column_label)
            if destination is None:
                if column_label not in unmatched and column_label not in ambiguous_labels:
                    unmatched.append(column_label)
                continue
            matched_pks.add(int(destination["pk"]))
            # **同じ停留所どうしの組は作らない。** 0 距離の乗車になり意味を持たない
            # （対キロ制の距離帯 `_apply_per_stop` と同じ扱い）
            if origin["pk"] == destination["pk"]:
                continue

            raw = cells[row_index][column_index] if column_index < len(cells[row_index]) else None
            try:
                value = _price(raw)
            except ValueError:
                warnings.append(f"{row_label} × {column_label} の「{raw}」を金額として読めません。")
                continue
            if value is None:
                continue
            entries.append(
                {
                    "origin_id": str(origin["stop_id"]),
                    "destination_id": str(destination["stop_id"]),
                    "origin_label": str(origin["stop_name"] or origin["stop_id"]),
                    "destination_label": str(destination["stop_name"] or destination["stop_id"]),
                    "price": f"{value.normalize():f}",
                }
            )

    if not matched_pks:
        raise ValidationError(
            "見出しがこの路線の停留所に 1 つも当たりませんでした。"
            "路線が合っているか確かめてください。",
            details={"field": "file", "route": route["route"]["name"]},
        )
    if not entries:
        raise ValidationError("金額が 1 つも読めませんでした。", details={"field": "file"})

    missing = [stop for stop in stops if int(stop["pk"]) not in matched_pks]
    if missing:
        # **表に出てこない停留所を伝える。** そこは運賃が引けない
        names = "、".join(str(stop["stop_name"]) for stop in missing[:8])
        warnings.append(
            f"表に出てこない停留所が {len(missing)} 件あります（{names}"
            f"{' ほか' if len(missing) > 8 else ''}）。運賃が引けません。"
        )

    return {
        "route": route["route"],
        "stops": len(stops),
        "entries": entries,
        "prices": sorted({entry["price"] for entry in entries}, key=Decimal),
        "warnings": warnings,
        "unmatched_headers": unmatched,
        "stops_not_in_table": [
            {"pk": stop["pk"], "stop_name": stop["stop_name"]} for stop in missing
        ],
    }


def apply_workbook(
    session: Session,
    dataset: Dataset,
    *,
    route_pk: int,
    content: bytes,
    currency: str = fare_service.DEFAULT_CURRENCY,
    payment_method: int = fare_service.PAYMENT_ON_BOARD,
    transfers: int | None = None,
    actor: User | None = None,
) -> dict[str, Any]:
    """読んだ Excel を当てる（停留所ごとのゾーン割り当て → ゾーン運賃表）。

    **1 つの操作にする。** ゾーンを付けてから運賃表を入れる、を順番にやらせると、
    途中で止まったときに「ゾーンはあるが運賃が無い」状態になる。
    """
    fare_service._validate_transfers(transfers)
    plan = preview(session, dataset, route_pk=route_pk, content=content)
    stops = fare_service.route_zone_stops(session, dataset, route_pk=route_pk)["stops"]

    assigned = 0
    for stop in stops:
        result = fare_service.assign_zone(
            session, dataset, zone_id=str(stop["stop_id"]), stop_pks=[stop["pk"]], actor=actor
        )
        assigned += int(result["updated"])

    entries = [
        {
            "origin_id": entry["origin_id"],
            "destination_id": entry["destination_id"],
            "price": entry["price"],
        }
        for entry in plan["entries"]
    ]

    applied = fare_service.apply_zone_matrix(
        session,
        dataset,
        entries=entries,
        currency=currency,
        payment_method=payment_method,
        transfers=transfers,
        route_pk=route_pk,
        actor=actor,
    )

    return {
        "route": plan["route"],
        "assigned_stops": assigned,
        "pairs": applied["pairs"],
        "fares": applied["fares"],
        "removed_rules": applied["removed_rules"],
        "warnings": plan["warnings"],
        "unmatched_headers": plan["unmatched_headers"],
    }


__all__ = ["MAX_STOPS", "MAX_UPLOAD_BYTES", "apply_workbook", "export_workbook", "preview"]
