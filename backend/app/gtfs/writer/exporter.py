"""GTFS の書き出し（設計書 G-3 / 要件28）。

**取り込んだものを失わずに書き戻す**のがこのモジュールの唯一の目的である。
そのために 4 つの規則を守る。

  1. **列順は原本に合わせる**（`dataset_files.header_columns`）。台帳が無ければ
     spec の順。列を並べ替えると差分が読めなくなる
  2. **未知列を元の位置へ戻す**（`extra_fields` / 要件6）。仕様に無い列を
     落とすと、取り込んだ人のデータを黙って捨てることになる
  3. **参照は GTFS ID で書く。** 解決できなかった参照は `raw_*_id` に退避して
     あるので、そちらを書く（設計書 D-1 原則2）。参照切れを空欄にすると
     壊れたデータが「無かったこと」になる
  4. **値の書式は G-2 に従う。** 秒 → `25:30:00`（24 時間超を保つ）、
     DATE → `20260401`、NULL → 空文字

出力するファイルの決め方（G-3）:

    gtfs_jp_4    旧版 JP 拡張を出力しない（提出用）
    gtfs_jp_3    旧版 JP 拡張も出力する
    as_imported  取り込み時にあったものを出力する（Round Trip の判定モード）

CSV は **CRLF・UTF-8（BOM なし）・最小限の引用**で書く（G-2）。
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased

from app.gtfs.gtfs_time import format_date, format_time
from app.gtfs.spec import get_spec
from app.gtfs.spec.types import FieldType, FileSpec
from app.gtfs.tables import TABLES, TableInfo, all_references
from app.integrations.archive import entry_basename
from app.logging import get_logger
from app.models.dataset import Dataset, DatasetFile

logger = get_logger(__name__)

# 行をまとめて読む単位。全行をメモリへ載せない（要件36）
CHUNK_ROWS = 2_000

TargetSpec = str  # "gtfs_jp_4" | "gtfs_jp_3" | "as_imported" | "international"


@dataclass(slots=True)
class ExportResult:
    """書き出した結果。"""

    file_counts: dict[str, int] = field(default_factory=dict)
    passthrough_files: list[str] = field(default_factory=list)
    skipped_legacy: list[str] = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        return sum(self.file_counts.values())


def export_to_zip(
    session: Session,
    dataset: Dataset,
    destination: Path,
    *,
    target_spec: TargetSpec,
    profile: str,
    original_zip: Path | None = None,
    progress: Any = None,
) -> ExportResult:
    """Dataset を ZIP へ書き出す。戻り値はファイルごとの行数。"""
    spec = get_spec("international" if target_spec == "international" else profile)
    inventory = _inventory(session, dataset.id)
    result = ExportResult()

    files = [item for item in spec.files if item.table is not None]
    destination.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, file_spec in enumerate(files):
            info = TABLES.get(file_spec.table or "")
            if info is None or info.virtual_spec is file_spec:
                continue

            if not _should_write(file_spec, target_spec, inventory):
                if file_spec.legacy_jp:
                    result.skipped_legacy.append(file_spec.filename)
                continue

            columns, rows = _table_rows(session, dataset, info, file_spec, inventory, target_spec)
            was_present = file_spec.filename in inventory
            written = _write_csv(archive, file_spec.filename, columns, rows)

            # 0 行のファイルは既定では出さない（GTFS はファイルの有無で
            # 「無い」を表す）。**取り込み時にあった空ファイルだけは残す** —
            # `as_imported` は原本との同一性を見るモードである（G-4）
            if written == 0 and not (target_spec == "as_imported" and was_present):
                _remove_entry(archive, file_spec.filename)
                continue

            result.file_counts[file_spec.filename] = written
            if progress is not None:
                progress(file_spec.filename, index + 1, len(files))

        # 仕様として扱っていないファイル（Tier D / 設計書 D-15）は原本から写す。
        # **編集も検査もしていないが、失わない**（要件6）
        excluded_files = (
            {item.filename for item in get_spec("gtfs_jp_3").files if item.legacy_jp}
            if target_spec == "international"
            else set()
        )
        result.passthrough_files = _copy_passthrough(
            archive, session, dataset, original_zip, excluded_files=excluded_files
        )

    return result


# -----------------------------------------------------------------------------
# 出力対象の決定
# -----------------------------------------------------------------------------
def _inventory(session: Session, dataset_id: int) -> dict[str, DatasetFile]:
    """取り込み台帳（ファイル名 → 記録）。列順と未知列の復元に使う。"""
    rows = session.scalars(select(DatasetFile).where(DatasetFile.dataset_id == dataset_id)).all()
    return {item.filename: item for item in rows if item.present}


def _should_write(
    file_spec: FileSpec, target_spec: TargetSpec, inventory: dict[str, DatasetFile]
) -> bool:
    """このファイルを出力するか（設計書 G-3 の表）。"""
    if target_spec == "as_imported":
        # 取り込み時にあったものを出す。手で作った行（台帳に無い）も落とさない
        return True
    if file_spec.legacy_jp:
        # 第4.0版では旧版拡張を出さない。**データは DB に残る**ので、
        # `export_target_spec` を変えれば再度出力できる（G-3）
        return target_spec == "gtfs_jp_3"
    return True


# -----------------------------------------------------------------------------
# 1 テーブル分の行
# -----------------------------------------------------------------------------
def _table_rows(
    session: Session,
    dataset: Dataset,
    info: TableInfo,
    file_spec: FileSpec,
    inventory: dict[str, DatasetFile],
    target_spec: TargetSpec,
) -> tuple[list[str], Iterator[dict[str, str]]]:
    """(列順, 行の反復) を返す。"""
    # 派生列（他の表からの集計）は CSV に書かない（`FieldSpec.derived`）
    spec_columns = [item.name for item in file_spec.fields if not item.derived]
    # **第4.0版では旧版の拡張列も書かない**（trips.jp_office_id）。参照先の
    # office_jp.txt を書かないので、残すと参照先の無い列になる。DB には残るので、
    # 第3版・取り込んだ構成のままで出せば戻る
    legacy_columns = (
        {item.name for item in file_spec.fields if item.legacy_jp}
        if target_spec == "gtfs_jp_4"
        else set()
    )
    unknown = (
        list(inventory[file_spec.filename].unknown_columns)
        if file_spec.filename in inventory
        else []
    )
    header = (
        list(inventory[file_spec.filename].header_columns)
        if file_spec.filename in inventory
        else []
    )

    # **列順は原本を優先する。**
    #
    # 原本に無かった列を無条件に足さない。全列を並べると、空欄だけの列が
    # 増えて原本と見比べにくくなる（G-4 は「空文字と列の欠落は同義」と
    # するが、**読む人にとっては別物**である）。**値がある列だけ足す** —
    # 編集で新しい列に値を入れた場合は落とさない。
    if header:
        columns = list(header)
        added = [name for name in spec_columns if name not in columns]
        columns += _columns_with_values(session, dataset, info, file_spec, added)
    else:
        columns = list(spec_columns)
    # **台帳（dataset_files）が無い複製 Dataset でも独自列を落とさない。**
    # 複製は台帳を引き継がないため、列順・未知列の記録は無いが、行そのものは
    # `extra_fields` にキーと値を持っている。台帳が無い場合も、あっても
    # （取り込み後に独自列を追加した場合も）実際に現れるキーを列へ戻す。
    # 既知列と同名のキーは正規の列に取られているので追加しない。
    known = set(file_spec.field_map())
    existing = set(columns)
    ledger_unknown = list(unknown)
    extra_names = ledger_unknown + [
        name
        for name in _extra_field_keys(session, dataset, info)
        if name not in set(ledger_unknown)
    ]
    extra_columns = [name for name in extra_names if name not in known and name not in existing]
    columns += extra_columns
    if target_spec == "international":
        legacy_columns.update(item.name for item in file_spec.fields if item.jp_extension)
        legacy_columns.update(name for name in columns if name.startswith("jp_"))
    columns = [name for name in columns if name not in legacy_columns]

    return columns, _iter_rows(session, dataset, info, file_spec, columns)


def _extra_field_keys(session: Session, dataset: Dataset, info: TableInfo) -> list[str]:
    """`extra_fields` に実在するキーを、その Dataset の行から集める。

    **全行をアプリへ読み込まない。** PostgreSQL の `jsonb_object_keys` で
    重複を除いたキーだけを取り、順序は常に同じになるよう並べ替える。
    行ごとにキーが異なるデータ（1 行目だけ `foo`、別の行は `bar`）でも
    どちらも列として出力される。空値のキーもキーが存在する限り残す。
    """
    model = info.model
    if not hasattr(model, "extra_fields"):
        return []

    key = func.jsonb_object_keys(model.extra_fields).label("key")
    statement: Select[Any] = select(key).distinct()
    if hasattr(model, "dataset_id"):
        statement = statement.where(model.dataset_id == dataset.id)
    elif info.parent_attr and info.parent_table:
        parent = TABLES[info.parent_table]
        statement = statement.join(
            parent.model, getattr(parent.model, parent.pk_attr) == getattr(model, info.parent_attr)
        ).where(parent.model.dataset_id == dataset.id)
    else:
        return []

    return sorted(str(value) for value in session.scalars(statement).all() if value)


def _columns_with_values(
    session: Session,
    dataset: Dataset,
    info: TableInfo,
    file_spec: FileSpec,
    candidates: list[str],
) -> list[str]:
    """`candidates` のうち、1 行でも値が入っている列。

    **1 本の集計で数える。** 列ごとに問い合わせると 15 往復になる。
    """
    if not candidates:
        return []

    by_name = {item.name: item for item in file_spec.fields if not item.derived}
    counts: list[Any] = []
    names: list[str] = []
    for name in candidates:
        spec_field = by_name.get(name)
        if spec_field is None:
            continue
        attr = spec_field.model_attr or name
        column = getattr(info.model, attr, None)
        if column is None:
            continue
        counts.append(func.count(column))
        names.append(name)
    if not counts:
        return []

    statement = select(*counts).select_from(info.model)
    if hasattr(info.model, "dataset_id"):
        statement = statement.where(info.model.dataset_id == dataset.id)
    elif info.parent_attr and info.parent_table:
        parent = TABLES[info.parent_table]
        statement = statement.join(
            parent.model, parent.model.pk == getattr(info.model, info.parent_attr)
        ).where(parent.model.dataset_id == dataset.id)

    row = session.execute(statement).one()
    return [name for name, filled in zip(names, row, strict=True) if filled]


def _iter_rows(
    session: Session,
    dataset: Dataset,
    info: TableInfo,
    file_spec: FileSpec,
    columns: list[str],
) -> Iterator[dict[str, str]]:
    """1 テーブル分の行を**1 本の SELECT で**流す（設計書 G-3）。

    **参照を行ごとに引かない。** 行ごとに親を SELECT すると `stop_times`
    10 万行で 20 万クエリになり、実測で 2 分かかった（同期の HTTP では
    成立しない）。GTFS ID は JOIN で復元する。

    解決できていない参照は退避列（`raw_*_id`）を書く。`coalesce` で
    「解決できた ID → 無ければ原本の値」の順に採る（設計書 D-1 原則2）。
    """
    model = info.model
    references = {item.field: item for item in all_references(info)}

    selects: list[Any] = []
    names: list[str] = []
    kinds: list[FieldType | None] = []
    joins: list[tuple[Any, Any]] = []
    parent_alias: Any = None

    for spec_field in file_spec.fields:
        if spec_field.derived:
            continue
        reference = references.get(spec_field.name)
        if reference is not None:
            target = TABLES[reference.table]
            key = target.gtfs_id_attr
            if key is None:
                continue
            alias = aliased(target.model)
            joins.append((alias, getattr(alias, target.pk_attr) == getattr(model, reference.attr)))
            if reference.attr == info.parent_attr:
                parent_alias = alias

            resolved: Any = getattr(alias, key)
            raw_attr = reference.raw_attr
            if raw_attr and hasattr(model, raw_attr):
                resolved = func.coalesce(resolved, getattr(model, raw_attr))
            selects.append(resolved)
            names.append(spec_field.name)
            # JOIN で引いた値は文字列。書式変換は要らない
            kinds.append(None)
            continue

        attr = spec_field.model_attr or spec_field.name
        column = getattr(model, attr, None)
        if column is None:
            continue
        selects.append(column)
        names.append(spec_field.name)
        kinds.append(spec_field.type)

    extra_index: int | None = None
    if hasattr(model, "extra_fields"):
        selects.append(model.extra_fields)
        extra_index = len(selects) - 1

    statement: Select[Any] = select(*selects)
    for alias, onclause in joins:
        statement = statement.outerjoin(alias, onclause)

    if hasattr(model, "dataset_id"):
        statement = statement.where(model.dataset_id == dataset.id)
    elif parent_alias is not None:
        # `stop_times` / `shape_points` は dataset_id を持たない（設計書 D-10）。
        # 親の JOIN は既に張ってあるので、それで絞る
        statement = statement.where(parent_alias.dataset_id == dataset.id)
    elif info.parent_attr and info.parent_table:
        parent = TABLES[info.parent_table]
        alias = aliased(parent.model)
        statement = statement.join(
            alias, getattr(alias, parent.pk_attr) == getattr(model, info.parent_attr)
        ).where(alias.dataset_id == dataset.id)

    # 安定した順序で出す（差分を読むときに行が飛び回らないように）
    order = [getattr(model, name) for name in info.default_sort if hasattr(model, name)]
    if order:
        statement = statement.order_by(*order)

    # **サーバサイドカーソルで流す。** 10 万行を一度にアプリへ載せない（要件36）
    result = session.execute(statement.execution_options(stream_results=True, yield_per=CHUNK_ROWS))
    for row in result:
        yield _row_to_csv(row, names, kinds, extra_index, columns)


def _row_to_csv(
    row: Any,
    names: list[str],
    kinds: list[FieldType | None],
    extra_index: int | None,
    columns: list[str],
) -> dict[str, str]:
    values: dict[str, str] = {}
    for index, name in enumerate(names):
        kind = kinds[index]
        value = row[index]
        values[name] = (
            "" if value is None else (str(value) if kind is None else _format(value, kind))
        )

    # 未知列（要件6）。**元の位置へ戻す**ため、列順は呼び出し側が決める
    if extra_index is not None:
        for key, value in (row[extra_index] or {}).items():
            if key not in values:
                values[key] = "" if value is None else str(value)

    return {name: values.get(name, "") for name in columns}


def _format(value: Any, field_type: FieldType) -> str:
    """値を GTFS の書式へ（設計書 G-2）。"""
    if value is None:
        return ""
    if field_type is FieldType.TIME:
        # **24 時間超を保つ**（`91800` → `25:30:00` / 要件11）
        return format_time(int(value))
    if field_type is FieldType.DATE:
        return format_date(value) if isinstance(value, date) else str(value)
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        # `repr` は往復する最短表記を返す（36.70154 が 36.701540000000004 に
        # ならない）。整数値の float は `.0` が付くが、G-4 で同値と扱う
        return repr(value)
    if isinstance(value, Decimal):
        # **末尾のゼロを落とす。** 運賃は NUMERIC なので `200` が
        # `Decimal("200.0000")` になり、そのまま書くと `200.0000` と出る。
        # 同値だが、原本と見比べる人には別物に見える
        # `normalize()` は大きな値を指数表記にする（1E+3）ので `:f` で戻す
        return f"{value.normalize():f}"
    return str(value)


# -----------------------------------------------------------------------------
# CSV / ZIP
# -----------------------------------------------------------------------------
def _write_csv(
    archive: zipfile.ZipFile, filename: str, columns: list[str], rows: Iterator[dict[str, str]]
) -> int:
    """1 ファイルを書く。戻り値は行数（ヘッダを除く）。

    **CRLF・UTF-8（BOM なし）** で書く（設計書 G-2）。引用は必要なときだけ
    （`csv.QUOTE_MINIMAL`）— 原本が引用していなかった値に引用を足すと
    差分が読みにくくなる。
    """
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(
        buffer, fieldnames=columns, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL
    )
    writer.writeheader()

    count = 0
    for row in rows:
        writer.writerow(row)
        count += 1

    archive.writestr(filename, buffer.getvalue().encode("utf-8"))
    return count


def _remove_entry(archive: zipfile.ZipFile, filename: str) -> None:
    """書いてしまった空ファイルを取り消す。

    `ZipFile` は削除 API を持たないので、目録から外す。中身は残るが、
    **読み手からは存在しない**（GTFS はファイルの有無で「無い」を表す）。
    """
    archive.NameToInfo.pop(filename, None)
    archive.filelist = [item for item in archive.filelist if item.filename != filename]


def _copy_passthrough(
    archive: zipfile.ZipFile,
    session: Session,
    dataset: Dataset,
    original_zip: Path | None,
    *,
    excluded_files: set[str],
) -> list[str]:
    """仕様として扱っていないファイルを原本 ZIP から写す（設計書 D-15）。"""
    unknown = session.scalars(
        select(DatasetFile.filename).where(
            DatasetFile.dataset_id == dataset.id,
            DatasetFile.present.is_(True),
            DatasetFile.recognized.is_(False),
        )
    ).all()
    if not unknown:
        return []
    if original_zip is None or not original_zip.exists():
        # 呼び出し側（Service）が事前に判定する。ここまで来たら記録だけ残す
        logger.warning(
            "passthrough files skipped: original zip missing",
            extra={"extra_fields": {"dataset_id": dataset.id, "files": list(unknown)}},
        )
        return []

    copied: list[str] = []
    with zipfile.ZipFile(original_zip) as source:
        # 元 ZIP はフォルダ付きのことがあるため、Import 時と同じく basename で照合する。
        available: dict[str, zipfile.ZipInfo] = {}
        for entry in source.infolist():
            if entry.is_dir():
                continue
            basename = entry_basename(entry)
            if basename in available:
                logger.warning(
                    "duplicate basename in original zip",
                    extra={"extra_fields": {"dataset_id": dataset.id, "file": basename}},
                )
                continue
            available[basename] = entry
        for filename in unknown:
            basename = Path(filename.replace("\\", "/")).name
            source_info = available.get(basename)
            if basename in excluded_files or source_info is None or filename in archive.NameToInfo:
                if source_info is None:
                    logger.warning(
                        "passthrough file missing in original zip",
                        extra={"extra_fields": {"dataset_id": dataset.id, "file": filename}},
                    )
                continue
            archive.writestr(filename, source.read(source_info))
            copied.append(filename)
    return copied


__all__ = ["ExportResult", "export_to_zip"]
