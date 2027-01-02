"""stops(停留所・駅)の Excel 出力・取り込み。

`fare_excel_service.py` と同じ「openpyxl で直接読み書きする」型を踏襲する。
値の検証・書き込みは汎用のテーブル編集（`gtfs_write_service.create_row` /
`update_row`）へそのまま渡す。必須項目・値の範囲・GTFS ID の重複などの
判定を Excel 用にもう一度書くと、いずれ画面での編集と食い違う。

**親駅(parent_station)・階層(level_id)は GTFS ID の文字列で受ける。** 画面の
参照列と同じ表現にすることで、Export したシートがそのまま Import し直せる。
シート内で「これから作る親」を先に参照する行があっても解決できるよう、
2 パスで書き込む — 1 パス目は親を素通りさせて全行を作成・更新し、2 パス目で
シート内の全 stop_id が出揃った状態で parent_station / level_id を解決する。

**行ごとに SAVEPOINT を張る。** `diff_service.apply_diff_set` と同じ理由
（1 件の失敗で他の行まで巻き戻さない）。Preview はさらに外側にもう 1 段
SAVEPOINT を張り、**必ず最後にロールバックする** — 検証だけを apply と
全く同じコード経路で行い、Preview 専用の判定ロジックを別に持たない。

**Excel 取り込みの新規作成は停留所名(stop_name)だけでも作れるようにする。**
一覧性のある Excel から素早く登録できることを優先し、以下は空欄なら Import
側で埋める（画面の表形式入力では座標を勝手に補わず、必須エラーにする）。

  - stop_id … Dataset 内で使われていない連番（1 起算）。**同じ停留所名が
    連続する行は 1 グループとして扱い**、そのグループに 1 つだけ連番を
    割り当てて「連番_001」「連番_002」...と枝番を振る（同じ場所の複数
    のりばを、名前だけ入れて上から並べたシートという想定）。連続しない
    （1 行だけの）名前はそのまま連番を裸で使う
  - stop_lat / stop_lon … Excel 取り込みでは東京都のおおよその位置（東京駅）
  - location_type … 0（停留所・のりば）

  ただし画面の表形式入力では、東京駅の座標を勝手に補わない。誤った位置の
  まま保存されるより、必須エラーで止めて利用者に地図から選ばせるほうが安全
  である（親を指定した行は親の位置を引き継ぐ）。また、表形式入力の新規行で
  既存の stop_id を指定した場合は、既存行の更新ではなく重複エラーにする。
"""

from __future__ import annotations

import contextlib
import io
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.params import SortKey
from app.errors import AppError, ValidationError
from app.gtfs.writer.excel import write_cell
from app.models.dataset import Dataset
from app.models.gtfs.core import Stop
from app.models.gtfs.optional import Level
from app.models.user import User
from app.services import dataset_service, excel_reader, gtfs_read_service, gtfs_write_service

# .xlsx は zip 圧縮されている。展開後のサイズではなく、届いたファイルの
# バイト数で先に切る（`fare_excel_service.MAX_UPLOAD_BYTES` と同じ理由）
MAX_UPLOAD_BYTES = 5 * 1024 * 1024

# これを超えるシートは 1 回の Import では扱わない（暴走・貼り付けミスの検知）。
# 停留所は事業者規模が大きくても数千件に収まることが多い
MAX_ROWS = 3000

# stops.txt の列そのもの（GTFS ID の文字列表現）。参照列（parent_station /
# level_id）は Export では展開形の文字列、Import では 2 パス目で解決する
COLUMNS = (
    "stop_id",
    "stop_code",
    "stop_name",
    "tts_stop_name",
    "stop_desc",
    "stop_lat",
    "stop_lon",
    "zone_id",
    "stop_url",
    "location_type",
    "parent_station",
    "stop_timezone",
    "wheelchair_boarding",
    "level_id",
    "platform_code",
    "stop_access",
)

# 参照列（Excel の見出しは stops.txt と同じ「展開形」の文字列。
# 内部 pk への解決は 2 パス目で行う）
_REFERENCE_COLUMNS = frozenset({"parent_station", "level_id"})

# Excel 取り込みの新規作成時、座標が空欄なら埋める既定値（東京駅）。
# 画面の表形式入力ではこの既定値を使わず、必須エラーにして入力を求める。
_DEFAULT_LAT = 35.681236
_DEFAULT_LON = 139.767125

# 空欄の stop_id に振る連番。同じ停留所名が続く行はこれの枝番にする
_NUMERIC_STOP_ID = re.compile(r"^\d+$")
_BRANCH_DIGITS = 3

# 停留所が 1 件も無い Dataset で Export したときのサンプル行。
# 標柱の枝番規則（`id_suggest_service` と同じ「親 stop_id + "_" + 2 桁の枝番」）
# に沿わせ、そのまま取り込んでも実例として使える形にする
_SAMPLE_ROWS: tuple[dict[str, Any], ...] = (
    {
        "stop_id": "1",
        "stop_name": "サンプル駅",
        "stop_lat": 35.681236,
        "stop_lon": 139.767125,
        "location_type": 1,
    },
    {
        "stop_id": "1_01",
        "stop_code": "01",
        "stop_name": "サンプル駅（のりば1）",
        "stop_lat": 35.681300,
        "stop_lon": 139.767230,
        "location_type": 0,
        "parent_station": "1",
        "platform_code": "1",
    },
    {
        "stop_id": "1_02",
        "stop_code": "02",
        "stop_name": "サンプル駅（のりば2）",
        "stop_lat": 35.681100,
        "stop_lon": 139.767050,
        "location_type": 0,
        "parent_station": "1",
        "platform_code": "2",
    },
)


def _rollback_row(savepoint: Any, row_number: int, cause: AppError) -> None:
    """1 行ぶんの SAVEPOINT を戻す。

    `create_row`/`update_row` は DB の整合性制約違反（`IntegrityError`）を
    検知すると **SAVEPOINT ではなくセッション全体を** `session.rollback()`
    する（1 リクエスト1行の通常の編集画面ではそれで正しい）。それがこの
    関数のループの中で起きると、この行の SAVEPOINT は既に閉じられており
    `.rollback()` が失敗する — さらに悪いことに、それより前の行で
    `savepoint.commit()` 済みの変更もまとめて巻き戻っている。**件数を
    誤って報告しない**ため、そうと分かった時点で取り込み全体を中断する
    （実際に DB へ commit されるのはリクエストの最後なので、ここで中断
    しても「静かにデータを失う」ことにはならない）。
    """
    try:
        savepoint.rollback()
    except SQLAlchemyError as exc:
        raise ValidationError(
            f"{row_number} 行目で予期しないエラーが発生したため、取り込みを中断しました"
            f"（この行より前の変更も反映されません）: {cause.message}",
            details={"row": row_number},
        ) from exc


def _find_stop_pk(session: Session, dataset_id: int, stop_id: str) -> int | None:
    return session.scalar(
        select(Stop.pk).where(Stop.dataset_id == dataset_id, Stop.stop_id == stop_id)
    )


def _find_level_pk(session: Session, dataset_id: int, level_id: str) -> int | None:
    return session.scalar(
        select(Level.pk).where(Level.dataset_id == dataset_id, Level.level_id == level_id)
    )


def _assign_auto_stop_ids(session: Session, dataset: Dataset, rows: list[_ParsedRow]) -> None:
    """stop_id が空欄の行に、この Dataset で未使用の連番を振る。

    シート内の並び順をそのまま見て、**停留所名が同じ行が連続するかたまり**
    を 1 グループとする。グループには連番を 1 つだけ割り当て、2 行以上の
    グループなら「連番_001」「連番_002」...と全行を枝番にする（裸の連番は
    使わない）。1 行だけのグループはその連番をそのまま使う。同じ場所の
    複数のりばを、名前だけ入れて上から並べただけのシートを想定している。
    明示的に stop_id を書いた行・エラー行は 1 行だけの独立したグループとして
    扱い（採番しない）、連番の基準を引き継がせない。
    """
    used_stop_ids = {
        str(stop_id)
        for (stop_id,) in session.execute(
            select(Stop.stop_id).where(Stop.dataset_id == dataset.id)
        ).all()
        if stop_id
    }
    # **シート内で明示的に指定された stop_id も避ける。** 数値 ID だけでなく
    # 「1_001」のような枝番付き ID も衝突候補に含める。DB だけを見ると、
    # まだ存在しない番号をシートの別の行が先取りしていたときや、既存の枝番と
    # 自動採番が衝突したときに、`_find_stop_pk` が「既にある」と誤認して
    # 別の行のつもりが更新として扱われて黙って上書きされてしまう。
    explicit_stop_ids = {
        str(row.values["stop_id"])
        for row in rows
        if row.error is None and row.values.get("stop_id")
    }
    used_stop_ids.update(explicit_stop_ids)
    reserved_bases: set[int] = set()
    for stop_id in used_stop_ids:
        match = re.match(r"^(\d+)(?:_\d+)?$", stop_id)
        if match:
            reserved_bases.add(int(match.group(1)))
    next_number = max(reserved_bases, default=0) + 1

    index = 0
    total = len(rows)
    while index < total:
        row = rows[index]
        if row.error is not None or row.values.get("stop_id"):
            index += 1
            continue

        name = row.values.get("stop_name")
        group = [row]
        end = index + 1
        while (
            end < total
            and rows[end].error is None
            and not rows[end].values.get("stop_id")
            and name
            and rows[end].values.get("stop_name") == name
        ):
            group.append(rows[end])
            end += 1

        while True:
            base_number = next_number
            next_number += 1
            if len(group) == 1:
                candidates = [str(base_number)]
            else:
                candidates = [
                    f"{base_number}_{branch:0{_BRANCH_DIGITS}d}"
                    for branch in range(1, len(group) + 1)
                ]
            if not any(candidate in used_stop_ids for candidate in candidates):
                break
        for member, stop_id in zip(group, candidates, strict=True):
            member.values["stop_id"] = stop_id
        used_stop_ids.update(candidates)
        index = end


def _flatten(row: dict[str, Any]) -> dict[str, Any]:
    """一覧 API の行（参照列は `{pk, gtfs_id, ...}` の展開形）を Excel 用の平らな値にする。"""
    out: dict[str, Any] = {}
    for column in COLUMNS:
        if column == "parent_station":
            ref = row.get("parent_station")
            out[column] = ref.get("stop_id") if ref else None
        elif column == "level_id":
            ref = row.get("level_id")
            out[column] = ref.get("level_id") if ref else None
        else:
            out[column] = row.get(column)
    return out


def export_workbook(session: Session, dataset: Dataset) -> tuple[bytes, bool]:
    """stops を Excel にする。1 件も無ければサンプル行を出す。

    戻り値の `bool` はサンプル行を出したかどうか（呼び出し側がファイル名を
    変える用）。
    """
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        result = gtfs_read_service.list_rows(
            session,
            dataset,
            "stops",
            page=page,
            page_size=200,
            sort=(SortKey(column="stop_id", descending=False),),
        )
        rows.extend(_flatten(item) for item in result.items)
        if not result.has_more:
            break
        page += 1

    is_sample = not rows
    if is_sample:
        rows = [dict(sample) for sample in _SAMPLE_ROWS]

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "停留所（サンプル）" if is_sample else "停留所"
    sheet.freeze_panes = "A2"

    for col, name in enumerate(COLUMNS, start=1):
        write_cell(sheet, 1, col, name)
    for row_index, row in enumerate(rows, start=2):
        for col, name in enumerate(COLUMNS, start=1):
            write_cell(sheet, row_index, col, row.get(name))

    for col in range(1, len(COLUMNS) + 1):
        sheet.column_dimensions[get_column_letter(col)].width = 16

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), is_sample


@dataclass(slots=True)
class _ParsedRow:
    row_number: int  # Excel 上の行番号（1 行目はヘッダー）
    values: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    pk: int | None = None
    version: int | None = None


def _mark_duplicate_stop_ids(parsed: list[_ParsedRow]) -> None:
    """シート内で stop_id が重複している行は、どちらが正か決められないので
    両方ともエラーにする（先着順で片方を当てると、あとから見て理由が分からない）。
    空欄（自動採番される行）はここでは対象にしない。
    """
    by_stop_id: dict[Any, list[_ParsedRow]] = defaultdict(list)
    for row in parsed:
        stop_id = row.values.get("stop_id")
        if row.error is None and stop_id:
            by_stop_id[stop_id].append(row)
    for stop_id, duplicates in by_stop_id.items():
        if len(duplicates) > 1:
            numbers = ", ".join(str(item.row_number) for item in duplicates)
            for item in duplicates:
                item.error = f"stop_id「{stop_id}」がシート内で重複しています（{numbers} 行目）。"


def _mark_existing_stop_ids_for_new_rows(
    session: Session, dataset_id: int, rows: list[_ParsedRow]
) -> None:
    """画面の新規行で既存 stop_id を指定したら重複エラーにする。

    Excel 取り込みは「既存 stop_id は更新」と文書化しているが、画面の表で
    新規行に入力した ID を既存行の更新として扱うと、利用者が新しい停留所を
    作ったつもりで既存の停留所を上書きしてしまう。編集行は `_pk` を持つので
    ここでは対象にしない。
    """
    for row in rows:
        if row.error is not None or row.pk is not None:
            continue
        stop_id = row.values.get("stop_id")
        if not stop_id:
            continue
        if _find_stop_pk(session, dataset_id, str(stop_id)) is not None:
            row.error = f"stop_id「{stop_id}」は既に使われています。"


def _parse_rows(content: bytes) -> tuple[list[_ParsedRow], list[str]]:
    """アップロードされた Excel を行データへ分ける。

    戻り値は (行のリスト, 見出しのうち stops のどの列にも当たらなかったもの)。
    """
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValidationError(
            f"ファイルが大きすぎます（{MAX_UPLOAD_BYTES // (1024 * 1024)}MB まで）。",
            details={"field": "file", "bytes": len(content)},
        )
    raw_rows = excel_reader.read_excel_rows(content, max_data_rows=MAX_ROWS)
    if not raw_rows:
        raise ValidationError(
            "表として読めませんでした（見出し行がありません）。", details={"field": "file"}
        )

    _, header_row = raw_rows[0]
    headers = [str(cell).strip() if cell is not None else "" for cell in header_row]
    unmatched_headers = sorted({h for h in headers if h and h not in COLUMNS})
    data_rows = raw_rows[1:]

    parsed: list[_ParsedRow] = []
    for row_number, raw_row in data_rows:
        values: dict[str, Any] = {}
        for header, cell in zip(headers, raw_row, strict=False):
            # **空欄は「触らない」を意味する。** stops には NOT NULL の列
            # （`location_type` 等）があり、空欄を明示的な null として送ると
            # 既存行の更新でその列を壊してしまう。新規作成では省略した列は
            # DB の既定値に任せる
            if header in COLUMNS and cell not in (None, ""):
                values[header] = cell
        # stop_id は空欄でよい（`_assign_auto_stop_ids` が埋める）。
        # 必須項目は stop_name のみ — ただし、その判定は `create_row` の
        # 検証（プロファイル依存）にそのまま任せる（ここで重複して書かない）
        parsed.append(_ParsedRow(row_number=row_number, values=values))

    _mark_duplicate_stop_ids(parsed)
    return parsed, unmatched_headers


def _parse_table_rows(raw_rows: list[dict[str, Any]]) -> list[_ParsedRow]:
    """画面の表形式入力（JSON の行配列）を行データへ分ける。

    新規入力や ID 指定の行は Excel と同じく空欄を無視する。
    一覧から読み込んだ行は版を照合し、明示された空欄を列のクリアとして扱う。
    """
    if len(raw_rows) > MAX_ROWS:
        raise ValidationError(
            f"行が多すぎます（{MAX_ROWS} 行まで）。",
            details={"field": "rows", "rows": len(raw_rows)},
        )
    parsed: list[_ParsedRow] = []
    for offset, raw in enumerate(raw_rows):
        row_number = offset + 1
        pk = raw.get("_pk")
        version = raw.get("_version")
        editing = "_pk" in raw or "_version" in raw
        if editing and (type(pk) is not int or pk < 1 or type(version) is not int or version < 1):
            parsed.append(_ParsedRow(row_number, error="停留所の識別情報が不正です。"))
            continue
        values: dict[str, Any] = {}
        for key, cell in raw.items():
            if key not in COLUMNS:
                continue
            if isinstance(cell, str):
                cell = cell.strip() or None
            if cell is None and not editing:
                continue
            values[key] = cell
        error = None
        if editing and not values.get("stop_id"):
            error = "編集対象の stop_id がありません。"
        parsed.append(_ParsedRow(row_number, values, error=error, pk=pk, version=version))

    if not parsed:
        raise ValidationError("入力された行がありません。", details={"field": "rows"})
    if not any(row.values or row.error for row in parsed):
        raise ValidationError("停留所名などの入力がある行がありません。", details={"field": "rows"})

    _mark_duplicate_stop_ids(parsed)
    return parsed


def _update_table_row(
    session: Session, dataset: Dataset, row: _ParsedRow, *, actor: User | None
) -> dict[str, Any]:
    assert row.pk is not None
    current = gtfs_read_service.get_model_row(session, dataset, "stops", row.pk)
    if current.stop_id != row.values["stop_id"]:
        raise ValidationError("停留所IDが変更されました。最新の一覧を開き直してください。")

    payload: dict[str, Any] = {"version": row.version}
    for column, value in row.values.items():
        if column == "stop_id":
            continue
        if column == "location_type" and value is None:
            raise ValidationError("種別を選択してください。")
        if column == "parent_station":
            parent_pk = _find_stop_pk(session, dataset.id, value) if value else None
            if value and parent_pk is None:
                raise ValidationError(f"親駅 stop_id「{value}」が見つかりません。")
            payload["parent_station_pk"] = parent_pk
        elif column == "level_id":
            level_pk = _find_level_pk(session, dataset.id, value) if value else None
            if value and level_pk is None:
                raise ValidationError(f"階層 level_id「{value}」が見つかりません。")
            payload["level_id_pk"] = level_pk
        else:
            payload[column] = value
    return gtfs_write_service.update_row(session, dataset, "stops", row.pk, payload, actor=actor)


_STOP_SNAPSHOT_FIELDS = (
    "stop_code",
    "stop_name",
    "tts_stop_name",
    "stop_desc",
    "stop_lat",
    "stop_lon",
    "zone_id",
    "stop_url",
    "location_type",
    "parent_station_pk",
    "stop_timezone",
    "wheelchair_boarding",
    "level_pk",
    "platform_code",
    "stop_access",
)


def _stop_snapshot(stop: Stop) -> dict[str, Any]:
    return {field: getattr(stop, field) for field in _STOP_SNAPSHOT_FIELDS}


def _validate_references(session: Session, dataset_id: int, rows: list[_ParsedRow]) -> None:
    """参照列（parent_station / level_id）を書き込む前に検証する。

    2 パス目で失敗した行を 1 パス目で作成・更新したまま残さないため、
    存在確認は作成前に済ませてエラー行として除外する。
    """
    existing_stop_ids = {
        str(stop_id)
        for (stop_id,) in session.execute(
            select(Stop.stop_id).where(Stop.dataset_id == dataset_id)
        ).all()
        if stop_id
    }
    sheet_new_stop_ids = {
        str(row.values["stop_id"])
        for row in rows
        if row.error is None and row.pk is None and row.values.get("stop_id")
    }
    for row in rows:
        if row.error is not None:
            continue
        parent_id = row.values.get("parent_station")
        if parent_id:
            available = existing_stop_ids
            if row.pk is None:
                available = available | sheet_new_stop_ids
            if str(parent_id) not in available:
                row.error = f"親駅 stop_id「{parent_id}」が見つかりません。"
                continue
        level_id = row.values.get("level_id")
        if level_id and _find_level_pk(session, dataset_id, str(level_id)) is None:
            row.error = f"階層 level_id「{level_id}」が見つかりません。"


def _undo_first_pass(
    session: Session,
    dataset: Dataset,
    pk: int,
    action: str,
    snapshot: dict[str, Any] | None,
    *,
    actor: User | None,
) -> str | None:
    """2 パス目で失敗した行の 1 パス目の変更を戻す。戻した種別を返す。"""
    current = gtfs_read_service.get_model_row(session, dataset, "stops", pk)
    if action == "create":
        gtfs_write_service.delete_row(
            session,
            dataset,
            "stops",
            pk,
            version=current.version,
            cascade=set(),
            actor=actor,
        )
        return "created"
    if snapshot is not None:
        payload = {**snapshot, "version": current.version}
        gtfs_write_service.update_row(session, dataset, "stops", pk, payload, actor=actor)
        return "updated"
    return None


def _row_item(row: _ParsedRow) -> dict[str, Any]:
    return {
        "row": row.row_number,
        "action": "error" if row.error else None,
        "pk": row.pk,
        "stop_id": row.values.get("stop_id"),
        "stop_name": row.values.get("stop_name"),
        "values": dict(row.values),
        "errors": [row.error] if row.error else [],
    }


def _apply_rows(
    session: Session,
    dataset: Dataset,
    rows: list[_ParsedRow],
    *,
    actor: User | None,
    table_input: bool = False,
) -> dict[str, Any]:
    created = 0
    updated = 0
    row_errors: list[dict[str, Any]] = []
    stop_id_to_pk: dict[Any, int] = {}
    items: dict[int, dict[str, Any]] = {row.row_number: _row_item(row) for row in rows}

    if table_input:
        _mark_existing_stop_ids_for_new_rows(session, dataset.id, rows)
    _assign_auto_stop_ids(session, dataset, rows)
    # 採番後に重複が無いことを再確認する（採番結果も含めて一意）
    _mark_duplicate_stop_ids(rows)
    _validate_references(session, dataset.id, rows)
    for row in rows:
        item = items[row.row_number]
        item["values"] = dict(row.values)
        item["stop_id"] = row.values.get("stop_id")
        item["stop_name"] = row.values.get("stop_name")
        if row.error:
            item["action"] = "error"
            item["errors"] = [row.error]

    # 2 パス目で参照を書き戻す行を、失敗時に元へ戻せるよう記録する
    snapshots: dict[int, dict[str, Any]] = {}
    first_pass: dict[int, tuple[str, int]] = {}

    # 1 パス目: parent_station / level_id を除いた列で作成・更新する
    for row in rows:
        item = items[row.row_number]
        if row.error is not None:
            row_errors.append({"row": row.row_number, "message": row.error})
            continue

        payload = {k: v for k, v in row.values.items() if k not in _REFERENCE_COLUMNS}
        stop_id = row.values["stop_id"]
        savepoint = session.begin_nested()
        try:
            existing_pk = _find_stop_pk(session, dataset.id, stop_id) if row.pk is None else None
            if row.pk is not None:
                current = gtfs_read_service.get_model_row(session, dataset, "stops", row.pk)
                snapshots[row.row_number] = _stop_snapshot(current)
                result = _update_table_row(session, dataset, row, actor=actor)
                updated += 1
                action = "update"
            elif existing_pk is not None:
                if table_input:
                    raise ValidationError(
                        f"stop_id「{stop_id}」は既に使われています。",
                        details={"field": "stop_id", "value": stop_id},
                    )
                current = gtfs_read_service.get_model_row(session, dataset, "stops", existing_pk)
                snapshots[row.row_number] = _stop_snapshot(current)
                payload["version"] = current.version
                result = gtfs_write_service.update_row(
                    session, dataset, "stops", existing_pk, payload, actor=actor
                )
                updated += 1
                action = "update"
            else:
                if not table_input:
                    # Excel 取り込みの新規作成は stop_name だけで作れるよう、
                    # 空欄の位置・種別を補う（画面の表形式入力では補わない）。
                    payload.setdefault("stop_lat", _DEFAULT_LAT)
                    payload.setdefault("stop_lon", _DEFAULT_LON)
                else:
                    # 親を指定して位置を空欄にした新規行は、親の位置を引き継ぐ。
                    parent_id = row.values.get("parent_station")
                    if parent_id and (
                        "stop_lat" not in payload or "stop_lon" not in payload
                    ):
                        parent_pk = stop_id_to_pk.get(parent_id) or _find_stop_pk(
                            session, dataset.id, str(parent_id)
                        )
                        if parent_pk is not None:
                            parent = session.get(Stop, parent_pk)
                            if parent is not None:
                                if "stop_lat" not in payload and parent.stop_lat is not None:
                                    payload["stop_lat"] = parent.stop_lat
                                if "stop_lon" not in payload and parent.stop_lon is not None:
                                    payload["stop_lon"] = parent.stop_lon
                payload.setdefault("location_type", 0)
                result = gtfs_write_service.create_row(
                    session, dataset, "stops", payload, actor=actor
                )
                created += 1
                action = "create"
            savepoint.commit()
            stop_id_to_pk[stop_id] = result["pk"]
            first_pass[row.row_number] = (action, int(result["pk"]))
            item["action"] = action
            item["pk"] = result.get("pk")
            item["version"] = result.get("version")
            item["values"] = _flatten(result)
            item["stop_id"] = item["values"].get("stop_id")
            item["stop_name"] = item["values"].get("stop_name")
        except AppError as exc:
            _rollback_row(savepoint, row.row_number, exc)
            row_errors.append({"row": row.row_number, "message": exc.message})
            item["action"] = "error"
            item["errors"].append(exc.message)
        session.flush()

    # 2 パス目: シート内の全 stop_id が出揃った状態で親駅・階層を解決する
    for row in rows:
        if (
            row.pk is not None
            or row.error is not None
            or row.values["stop_id"] not in stop_id_to_pk
        ):
            continue
        item = items[row.row_number]

        def revert_first_pass(
            message: str, row: _ParsedRow = row, item: dict[str, Any] = item
        ) -> None:
            nonlocal created, updated
            info = first_pass.get(row.row_number)
            if info is not None:
                action_done, pk_done = info
                undone = _undo_first_pass(
                    session,
                    dataset,
                    pk_done,
                    action_done,
                    snapshots.get(row.row_number),
                    actor=actor,
                )
                if undone == "created":
                    created -= 1
                elif undone == "updated":
                    updated -= 1
                first_pass.pop(row.row_number, None)
                stop_id_to_pk.pop(row.values["stop_id"], None)
                item["action"] = "error"
                refreshed = (
                    gtfs_read_service.get_model_row(session, dataset, "stops", pk_done)
                    if action_done == "update"
                    else None
                )
                if refreshed is not None:
                    item["values"] = _flatten(refreshed)
                    item["version"] = refreshed.version
            row.error = message
            row_errors.append({"row": row.row_number, "message": message})
            item["errors"].append(message)

        update_payload: dict[str, Any] = {}
        parent_id = row.values.get("parent_station")
        if parent_id:
            parent_pk = stop_id_to_pk.get(parent_id) or _find_stop_pk(
                session, dataset.id, parent_id
            )
            if parent_pk is None:
                revert_first_pass(f"親駅 stop_id「{parent_id}」が見つかりません。")
                continue
            update_payload["parent_station_pk"] = parent_pk
            # 親を指定して緯度経度を空欄にした行は、親の位置を引き継ぐ。
            # 同じ場所ののりばを名前だけで追加したときに東京駅の既定値へ
            # 落ちないようにする（利用者が明示した値は上書きしない）
            if "stop_lat" not in row.values or "stop_lon" not in row.values:
                parent = session.get(Stop, parent_pk)
                if parent is not None:
                    if "stop_lat" not in row.values and parent.stop_lat is not None:
                        update_payload["stop_lat"] = parent.stop_lat
                    if "stop_lon" not in row.values and parent.stop_lon is not None:
                        update_payload["stop_lon"] = parent.stop_lon

        level_id = row.values.get("level_id")
        if level_id:
            level_pk = _find_level_pk(session, dataset.id, level_id)
            if level_pk is None:
                revert_first_pass(f"階層 level_id「{level_id}」が見つかりません。")
                continue
            update_payload["level_id_pk"] = level_pk

        if not update_payload:
            continue

        pk = stop_id_to_pk[row.values["stop_id"]]
        savepoint = session.begin_nested()
        try:
            current = gtfs_read_service.get_model_row(session, dataset, "stops", pk)
            update_payload["version"] = current.version
            result = gtfs_write_service.update_row(
                session, dataset, "stops", pk, update_payload, actor=actor
            )
            savepoint.commit()
            item["values"] = _flatten(result)
            item["stop_id"] = item["values"].get("stop_id")
            item["stop_name"] = item["values"].get("stop_name")
        except AppError as exc:
            _rollback_row(savepoint, row.row_number, exc)
            revert_first_pass(exc.message)
        session.flush()

    return {
        "rows": len(rows),
        "created": created,
        "updated": updated,
        "errors": row_errors,
        "items": [items[row.row_number] for row in rows],
    }


def preview(session: Session, dataset: Dataset, *, content: bytes) -> dict[str, Any]:
    """Excel を読み、実際に適用した場合の結果を返す（書き込まない）。

    **apply と全く同じ経路を通してから、最後に丸ごとロールバックする。**
    Preview 専用の判定を別に持つと、いずれ apply 側だけ直して食い違う。
    """
    dataset_service.ensure_editable(dataset)
    rows, unmatched_headers = _parse_rows(content)
    outer = session.begin_nested()
    try:
        result = _apply_rows(session, dataset, rows, actor=None)
    finally:
        # `_apply_rows` が行ごとの SAVEPOINT より広い範囲を巻き戻した
        # 場合（`_rollback_row` 参照）、この外側の SAVEPOINT も既に
        # 閉じている。二重にロールバックしようとして失敗しても、
        # 「書き込まない」という Preview の前提はどのみち保たれている
        with contextlib.suppress(SQLAlchemyError):
            outer.rollback()
    return {**result, "unmatched_headers": unmatched_headers}


def apply_workbook(
    session: Session, dataset: Dataset, *, content: bytes, actor: User | None
) -> dict[str, Any]:
    """Excel を読み、実際に stops へ書き込む。"""
    dataset_service.ensure_editable(dataset)
    rows, unmatched_headers = _parse_rows(content)
    result = _apply_rows(session, dataset, rows, actor=actor)
    return {**result, "unmatched_headers": unmatched_headers}


# =============================================================================
# 画面の表形式入力（JSON の行配列）
# =============================================================================
def preview_table(
    session: Session, dataset: Dataset, *, rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """表形式入力の内容を、適用した場合と同じ経路で検証して返す（書き込まない）。"""
    dataset_service.ensure_editable(dataset)
    parsed = _parse_table_rows(rows)
    outer = session.begin_nested()
    try:
        result = _apply_rows(
            session, dataset, parsed, actor=None, table_input=True
        )
    finally:
        with contextlib.suppress(SQLAlchemyError):
            outer.rollback()
    return result


def apply_table(
    session: Session, dataset: Dataset, *, rows: list[dict[str, Any]], actor: User | None
) -> dict[str, Any]:
    """画面の表形式入力を stops へ書き込む。"""
    dataset_service.ensure_editable(dataset)
    parsed = _parse_table_rows(rows)
    return _apply_rows(session, dataset, parsed, actor=actor, table_input=True)


__all__ = [
    "MAX_ROWS",
    "MAX_UPLOAD_BYTES",
    "apply_table",
    "apply_workbook",
    "export_workbook",
    "preview",
    "preview_table",
]
