"""読み仮名・翻訳の高水準 API（API 設計 6-7 / 設計書 A-5-4）。

`translations.txt` は汎用の翻訳テーブルで、GTFS-JP はそこへ**読み仮名**
（`ja-Hrkt`）を入れる。編集する人が意識するのは「この停留所の読み」であって
「translations の何行目」ではないため、構造を隠した層を用意する。

隠す必要がある理由が 2 つある。

  1. **指定方式が 2 通りある。** `record_id` 方式（対象行を ID で指す）と
     `field_value` 方式（同じ文字列すべてに効く）。仕様上どちらも正当で、
     両方あれば `record_id` が優先される（設計書 A-5-4）
  2. **対象列は spec が持つ。** どの列に読みが要る／推奨かはプロファイル
     依存であり、画面に列挙させると乖離する

「どちらの方式で解決されたか（`via`）」を必ず返す。これを見せないと
「入力したのに反映されない」（=`record_id` 側が優先されている）状況が
利用者にとって説明不能になる。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.errors import NotFoundError, ValidationError
from app.gtfs.spec import get_spec
from app.gtfs.spec.types import Requirement
from app.gtfs.tables import TABLES, TableInfo
from app.models.dataset import Dataset
from app.models.gtfs.core import StopTime, Trip
from app.models.gtfs.optional import Translation
from app.models.user import User
from app.repositories.gtfs_repository import TABLE_TO_TRANSLATION_NAME
from app.services import audit_service, dataset_service, validation_service

# GTFS-JP の読み仮名の言語コード（設計書 A-5-4）
READING_LANGUAGE = "ja-Hrkt"

# 解決方式
METHOD_RECORD_ID = "record_id"
METHOD_FIELD_VALUE = "field_value"
METHODS = (METHOD_RECORD_ID, METHOD_FIELD_VALUE)

# 欠落一覧の 1 回の上限。数万件を一度に返しても作業できない
MISSING_LIMIT = 500


@dataclass(frozen=True, slots=True)
class ReadingTarget:
    """読み仮名を設定できる「テーブル × 列」。"""

    table: str
    field: str
    # ja-Hrkt が必須か推奨か（GTFS-JP の区分）
    requirement: Requirement
    label: str

    @property
    def severity(self) -> str:
        """欠落したときの重大度。Validation と同じ判断を返す。"""
        return "ERROR" if self.requirement is Requirement.REQUIRED else "WARNING"


def reading_targets(dataset: Dataset) -> list[ReadingTarget]:
    """この Dataset で読み仮名の対象になる列（プロファイル依存）。"""
    profile = validation_service.resolve_profile(dataset)
    spec = get_spec(profile)

    targets: list[ReadingTarget] = []
    for file_spec in spec.files:
        table = file_spec.table
        if table is None or table not in TABLE_TO_TRANSLATION_NAME:
            continue
        for reading in file_spec.reading_fields:
            targets.append(
                ReadingTarget(
                    table=table,
                    field=reading.field,
                    requirement=reading.reading_requirement,
                    label=file_spec.field_map()[reading.field].label
                    if reading.field in file_spec.field_map()
                    else reading.field,
                )
            )
    return targets


def _target_or_error(dataset: Dataset, table: str, field: str) -> ReadingTarget:
    for target in reading_targets(dataset):
        if target.table == table and target.field == field:
            return target
    raise ValidationError(
        f"{table}.{field} は読み仮名の対象ではありません。",
        details={
            "table": table,
            "field": field,
            "available": [
                {"table": item.table, "field": item.field} for item in reading_targets(dataset)
            ],
        },
    )


def _has_record_identifier(info: TableInfo) -> bool:
    """GTFS ID（と stop_times の record_sub_id）で対象行を指せるか。"""
    return info.gtfs_id_attr is not None or info.name == "stop_times"


def _info_or_error(table: str) -> TableInfo:
    info = TABLES.get(table)
    if info is None or not _has_record_identifier(info):
        raise ValidationError(
            f"このテーブルには読み仮名を設定できません: {table}",
            details={"table": table},
        )
    return info


def _record_query(info: TableInfo, field: str) -> tuple[Any, Any, Any, Any | None, Any, Any]:
    """(SELECT 文, pk 列, ID 列, サブ ID 列または None, 値列, Dataset 条件列) を返す。"""
    pk_column = _column(info, info.pk_attr)
    value_column = _column(info, field)
    if info.name == "stop_times":
        id_column = Trip.trip_id
        sub_column = cast(StopTime.stop_sequence, String)
        statement = (
            select(pk_column, id_column, sub_column, value_column)
            .select_from(StopTime)
            .join(Trip, StopTime.trip_pk == Trip.pk)
        )
        return statement, pk_column, id_column, sub_column, value_column, Trip.dataset_id
    id_column = _column(info, info.gtfs_id_attr or info.pk_attr)
    statement = select(pk_column, id_column, value_column)
    return statement, pk_column, id_column, None, value_column, info.model.dataset_id


def _column(info: TableInfo, attr: str) -> InstrumentedAttribute[Any]:
    attribute: InstrumentedAttribute[Any] = getattr(info.model, attr)
    return attribute


def _fetch_records(
    session: Session,
    dataset: Dataset,
    info: TableInfo,
    field: str,
    record_pks: list[int] | None,
    *,
    limit: int,
    offset: int = 0,
) -> list[tuple[int, str, str | None, Any]]:
    """(pk, GTFS ID, record_sub_id, 元の値) を取る。"""
    statement, pk_column, _id_column, _sub_column, _value_column, dataset_column = _record_query(
        info, field
    )
    statement = statement.where(dataset_column == dataset.id)
    if record_pks:
        statement = statement.where(pk_column.in_(record_pks))

    rows = session.execute(statement.order_by(pk_column).limit(limit).offset(offset)).all()
    result: list[tuple[int, str, str | None, Any]] = []
    for row in rows:
        if info.name == "stop_times":
            result.append((int(row[0]), str(row[1]), str(row[2]), row[3]))
        else:
            result.append((int(row[0]), str(row[1]), None, row[2]))
    return result


def _fetch_translations(
    session: Session,
    dataset: Dataset,
    table: str,
    field: str,
    record_keys: list[tuple[str, str | None]],
    values: list[str],
    languages: list[str],
) -> tuple[dict[tuple[str, str, str], Translation], dict[tuple[str, str], Translation]]:
    """`record_id` 方式と `field_value` 方式をまとめて引く。

    戻り値は (((record_id, record_sub_id, language) → 行),
    (field_value, language) → 行)。record_sub_id が無い表では空文字を使う。
    """
    translation_table = TABLE_TO_TRANSLATION_NAME[table]

    record_ids = list({key[0] for key in record_keys})
    conditions = []
    if record_ids:
        conditions.append(Translation.record_id.in_(record_ids))
    if values:
        conditions.append(Translation.field_value.in_(values))
    if not conditions:
        return {}, {}

    statement = select(Translation).where(
        Translation.dataset_id == dataset.id,
        Translation.table_name == translation_table,
        Translation.field_name == field,
        Translation.language.in_(languages),
        or_(*conditions),
    )

    by_record: dict[tuple[str, str, str], Translation] = {}
    by_value: dict[tuple[str, str], Translation] = {}

    for row in session.scalars(statement).all():
        if row.record_id is not None:
            key = (row.record_id, row.record_sub_id or "", row.language)
            by_record[key] = row
        elif row.field_value is not None:
            by_value[(row.field_value, row.language)] = row

    return by_record, by_value


def list_readings(
    session: Session,
    dataset: Dataset,
    *,
    table: str,
    field: str,
    record_pks: list[int] | None = None,
    languages: list[str] | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """複数レコードの読み仮名を一括で取る（API 設計 6-7）。"""
    _target_or_error(dataset, table, field)
    info = _info_or_error(table)
    resolved_languages = languages or [READING_LANGUAGE]

    records = _fetch_records(session, dataset, info, field, record_pks, limit=limit, offset=offset)
    by_record, by_value = _fetch_translations(
        session,
        dataset,
        table,
        field,
        [(item[1], item[2]) for item in records],
        [item[3] for item in records if item[3]],
        resolved_languages,
    )

    items: list[dict[str, Any]] = []
    for record_pk, record_id, record_sub_id, value in records:
        translations: dict[str, Any] = {}
        for language in resolved_languages:
            # **`record_id` 方式を優先する**（設計書 A-5-4）。
            # 実際に適用される読みがどちらに由来するかを `via` で返す。
            row = by_record.get((record_id, record_sub_id or "", language))
            via = METHOD_RECORD_ID
            if row is None and value:
                row = by_value.get((value, language))
                via = METHOD_FIELD_VALUE
            if row is None:
                continue
            translations[language] = {
                "text": row.translation,
                "via": via,
                "translation_pk": row.pk,
            }

        items.append(
            {
                "table": table,
                "record_pk": record_pk,
                "record_id": record_id,
                "record_sub_id": record_sub_id,
                "field": field,
                "value": value,
                "translations": translations,
            }
        )

    return {"items": items}


def same_value_records(
    session: Session,
    dataset: Dataset,
    *,
    table: str,
    field: str,
    record_pk: int,
    language: str,
    limit: int = 200,
) -> dict[str, Any]:
    """同じ表記を持つ行を数える（一括設定を持ちかけるための材料）。

    **同じ名前の停留所は実データに普通にある**（同一停留所の複数の標柱、
    別ルートの同名停留所）。1 つ読みを入れるたびに同じ文字を打たせない。

    `field_value` 方式で 1 行にまとめられるが、**同名別読み**（例: 「本町」を
    ほんちょう / ほんまち と読み分ける）を潰す恐れがあるため、まとめるかどうかは
    利用者に選ばせる。ここはその判断材料を返すだけで、書き込みはしない。

    `record_reading_count` は「その行だけの読み（`record_id` 方式）が既にある数」。
    **`record_id` 方式は `field_value` 方式より優先される**ので、まとめても
    そこは変わらない。黙って「置き換えた」と言わないために数を返す。
    """
    _target_or_error(dataset, table, field)
    info = _info_or_error(table)

    records = _fetch_records(session, dataset, info, field, [record_pk], limit=1)
    if not records:
        raise NotFoundError(
            "対象の行が見つかりません。", details={"table": table, "record_pk": record_pk}
        )
    _, _, _, value = records[0]

    if not value:
        # 元の値が空。まとめる対象を「空文字が同じ行」にはしない
        return {
            "value": None,
            "count": 0,
            "records": [],
            "record_reading_count": 0,
        }

    if info.name == "stop_times":
        pk_column = _column(info, info.pk_attr)
        id_column = Trip.trip_id
        sub_column = cast(StopTime.stop_sequence, String)
        value_column = _column(info, field)
        dataset_condition = Trip.dataset_id == dataset.id
        statement = (
            select(pk_column, id_column, sub_column)
            .select_from(StopTime)
            .join(Trip, StopTime.trip_pk == Trip.pk)
            .where(dataset_condition, value_column == value)
            .order_by(pk_column)
            .limit(limit)
        )
        rows = session.execute(statement).all()
        total = session.scalar(
            select(func.count())
            .select_from(StopTime)
            .join(Trip, StopTime.trip_pk == Trip.pk)
            .where(dataset_condition, value_column == value)
        )
        record_keys: list[tuple[str, str | None]] = [(str(row[1]), str(row[2])) for row in rows]
        by_record, _by_value = _fetch_translations(
            session, dataset, table, field, record_keys, [value], [language]
        )
        covered = sum(1 for item in record_keys if (item[0], item[1], language) in by_record)
        return {
            "value": value,
            "count": int(total or 0),
            "records": [{"record_pk": int(row[0]), "record_id": str(row[1])} for row in rows],
            "record_reading_count": covered,
        }

    pk_column = _column(info, info.pk_attr)
    id_column = _column(info, info.gtfs_id_attr or info.pk_attr)
    value_column = _column(info, field)

    rows = session.execute(
        select(pk_column, id_column)
        .where(info.model.dataset_id == dataset.id, value_column == value)
        .order_by(pk_column)
        .limit(limit)
    ).all()

    total = session.scalar(
        select(func.count())
        .select_from(info.model)
        .where(info.model.dataset_id == dataset.id, value_column == value)
    )

    plain_record_keys: list[tuple[str, str | None]] = [(str(row[1]), None) for row in rows]
    by_record, _by_value = _fetch_translations(
        session, dataset, table, field, plain_record_keys, [value], [language]
    )
    covered = sum(1 for item in plain_record_keys if (item[0], "", language) in by_record)

    return {
        "value": value,
        "count": int(total or 0),
        "records": [{"record_pk": int(row[0]), "record_id": str(row[1])} for row in rows],
        "record_reading_count": covered,
    }


def upsert_reading(
    session: Session,
    dataset: Dataset,
    *,
    table: str,
    field: str,
    record_pk: int,
    language: str,
    text: str,
    method: str = METHOD_RECORD_ID,
    actor: User | None = None,
) -> dict[str, Any]:
    """読み仮名を登録・更新する（UPSERT）。

    `record_id` 方式を既定にするのは、**同名の停留所に別の読みを付けられる**
    ためである。`field_value` 方式は「同じ表記すべてに同じ読み」を一度に
    設定できるが、同名別読み（例: 別事業者の同名停留所）を作れなくなる。
    """
    dataset_service.ensure_editable(dataset)
    target = _target_or_error(dataset, table, field)
    info = _info_or_error(table)

    if method not in METHODS:
        raise ValidationError(
            f"method は {' / '.join(METHODS)} のいずれかです。",
            details={"field": "method", "value": method},
        )
    if not text.strip():
        raise ValidationError(
            "読み仮名が空です。削除する場合は DELETE を使ってください。",
            details={"field": "text"},
        )

    records = _fetch_records(session, dataset, info, field, [record_pk], limit=1)
    if not records:
        raise NotFoundError(
            "対象の行が見つかりません。", details={"table": table, "record_pk": record_pk}
        )
    _, record_id, record_sub_id, value = records[0]

    if method == METHOD_FIELD_VALUE and not value:
        raise ValidationError(
            "元の値が空のため field_value 方式では設定できません。",
            details={"field": "method", "hint": "record_id 方式を使ってください。"},
        )

    translation_table = TABLE_TO_TRANSLATION_NAME[table]
    conditions = [
        Translation.dataset_id == dataset.id,
        Translation.table_name == translation_table,
        Translation.field_name == field,
        Translation.language == language,
    ]
    if method == METHOD_RECORD_ID:
        conditions.append(Translation.record_id == record_id)
        conditions.append(
            Translation.record_sub_id.is_(None)
            if record_sub_id is None
            else Translation.record_sub_id == record_sub_id
        )
    else:
        conditions.append(Translation.field_value == value)
        conditions.append(Translation.record_id.is_(None))
        conditions.append(Translation.record_sub_id.is_(None))

    existing = session.scalars(select(Translation).where(*conditions)).first()

    before = existing.translation if existing is not None else None

    if existing is None:
        row = Translation(
            dataset_id=dataset.id,
            table_name=translation_table,
            field_name=field,
            language=language,
            translation=text.strip(),
            record_id=record_id if method == METHOD_RECORD_ID else None,
            record_sub_id=record_sub_id if method == METHOD_RECORD_ID else None,
            field_value=value if method == METHOD_FIELD_VALUE else None,
            created_by=actor.id if actor else None,
            updated_by=actor.id if actor else None,
        )
        session.add(row)
    else:
        row = existing
        row.translation = text.strip()
        if actor is not None:
            row.updated_by = actor.id

    session.flush()

    audit_service.record(
        session,
        # `action` の語彙は設計書 E-7 が固定している（CHECK 制約）。
        # 読み仮名の編集は translations の UPDATE として記録し、
        # `entity_type` で読み仮名編集だと分かるようにする。
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="translations",
        entity_id=row.pk,
        entity_gtfs_id=record_id,
        summary=f"{table}.{field}（{record_id}）の {language} を「{text.strip()}」に設定",
        before={"translation": before} if before is not None else None,
        after={"translation": row.translation, "method": method},
    )

    return {
        "table": table,
        "record_pk": record_pk,
        "record_id": record_id,
        "field": field,
        "value": value,
        "language": language,
        "text": row.translation,
        "via": method,
        "translation_pk": row.pk,
        "severity_if_missing": target.severity,
    }


def delete_reading(
    session: Session,
    dataset: Dataset,
    *,
    table: str,
    field: str,
    record_pk: int,
    language: str,
    actor: User | None = None,
) -> dict[str, Any]:
    """読み仮名を削除する。両方式の行があれば両方消す。

    片方だけ消すと「消したのに残っている」（もう一方が効いている）状態に
    なるため、この API では対象レコードに効いている行をすべて消す。
    """
    dataset_service.ensure_editable(dataset)
    _target_or_error(dataset, table, field)
    info = _info_or_error(table)

    records = _fetch_records(session, dataset, info, field, [record_pk], limit=1)
    if not records:
        raise NotFoundError(
            "対象の行が見つかりません。", details={"table": table, "record_pk": record_pk}
        )
    _, record_id, record_sub_id, value = records[0]
    translation_table = TABLE_TO_TRANSLATION_NAME[table]

    record_condition = Translation.record_id == record_id
    if record_sub_id is not None:
        record_condition = and_(record_condition, Translation.record_sub_id == record_sub_id)
    conditions = [record_condition]
    if value:
        conditions.append(Translation.field_value == value)

    rows = session.scalars(
        select(Translation).where(
            Translation.dataset_id == dataset.id,
            Translation.table_name == translation_table,
            Translation.field_name == field,
            Translation.language == language,
            or_(*conditions),
        )
    ).all()

    deleted = 0
    for row in rows:
        session.delete(row)
        deleted += 1
    session.flush()

    if deleted:
        audit_service.record(
            session,
            action="DELETE",
            actor=actor,
            dataset=dataset,
            entity_type="translations",
            entity_gtfs_id=record_id,
            summary=f"{table}.{field}（{record_id}）の {language} を削除",
        )

    return {"deleted": deleted}


def _missing_statement(dataset: Dataset, target: ReadingTarget, language: str) -> Any:
    """「値があるのに読みが無い」行を選ぶ SELECT（pk, GTFS ID, サブ ID, 元の値）。

    値そのものが無ければ読みも要らない（空欄に読みを付ける作業は存在しない）ため、
    `missing_readings` と `target_missing_counts` の両方がこの条件を共有する。
    """
    info = TABLES[target.table]
    translation_table = TABLE_TO_TRANSLATION_NAME[target.table]
    pk_column = _column(info, info.pk_attr)
    value_column = _column(info, target.field)

    if info.name == "stop_times":
        id_column = Trip.trip_id
        sub_column = cast(StopTime.stop_sequence, String)
        record_match = and_(
            Translation.record_id == id_column.cast(Translation.record_id.type),
            Translation.record_sub_id == sub_column.cast(Translation.record_sub_id.type),
        )
        statement = (
            select(pk_column, id_column, sub_column, value_column)
            .join(Trip, StopTime.trip_pk == Trip.pk)
            .where(
                Trip.dataset_id == dataset.id,
                value_column.isnot(None),
                value_column != "",
            )
        )
    else:
        id_column = _column(info, info.gtfs_id_attr)  # type: ignore[arg-type]
        record_match = Translation.record_id == id_column.cast(Translation.record_id.type)
        statement = select(pk_column, id_column, value_column).where(
            info.model.dataset_id == dataset.id,
            value_column.isnot(None),
            value_column != "",
        )

    exists_record = (
        select(Translation.pk)
        .where(
            Translation.dataset_id == dataset.id,
            Translation.table_name == translation_table,
            Translation.field_name == target.field,
            Translation.language == language,
            or_(record_match, Translation.field_value == value_column),
        )
        .exists()
    )

    return statement.where(~exists_record).order_by(pk_column)


def target_missing_counts(
    session: Session, dataset: Dataset, language: str = READING_LANGUAGE
) -> dict[tuple[str, str], int]:
    """対象（テーブル × 列）ごとの欠落件数。

    **「⚪️の翻訳をつくる」の入口に使う。** どの対象から手を付けるとどれだけ
    片付くかを、行を取得せず件数だけで示す（画面 12 章の作業選択パネル）。
    """
    counts: dict[tuple[str, str], int] = {}
    for target in reading_targets(dataset):
        info = TABLES.get(target.table)
        if info is None or not _has_record_identifier(info):
            counts[(target.table, target.field)] = 0
            continue
        statement = _missing_statement(dataset, target, language)
        found = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
        counts[(target.table, target.field)] = int(found)
    return counts


def missing_readings(
    session: Session,
    dataset: Dataset,
    *,
    language: str = READING_LANGUAGE,
    tables: list[str] | None = None,
    field: str | None = None,
    limit: int = MISSING_LIMIT,
) -> dict[str, Any]:
    """読み仮名が欠けているレコードの一覧（API 設計 6-7）。

    Validation の結果からも同じ情報は得られるが、**「埋める」作業に特化した
    一覧**を別に持つ。GTFS-JP 移行で最も作業量が多い画面がこれを使うため、
    汎用の指摘一覧を経由させるより直接的である（設計書 A-5-6）。
    """
    targets = reading_targets(dataset)
    if tables:
        targets = [item for item in targets if item.table in tables]
    if field:
        # **列まで絞る。** 同じテーブルに複数の対象列があると（例: routes の
        # route_long_name と route_desc）、テーブル指定だけでは混ざって出る。
        targets = [item for item in targets if item.field == field]

    items: list[dict[str, Any]] = []
    counts = {"ERROR": 0, "WARNING": 0}
    total = 0

    for target in targets:
        info = TABLES.get(target.table)
        if info is None or not _has_record_identifier(info):
            continue

        statement = _missing_statement(dataset, target, language)

        found = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
        total += int(found)
        counts[target.severity] = counts.get(target.severity, 0) + int(found)

        remaining = max(0, limit - len(items))
        if remaining == 0:
            continue

        result_rows = session.execute(statement.limit(remaining)).all()
        for row in result_rows:
            if info.name == "stop_times":
                record_pk, record_id, record_sub_id, value = row
            else:
                record_pk, record_id, value = row
                record_sub_id = None
            items.append(
                {
                    "table": target.table,
                    "field": target.field,
                    "record_pk": int(record_pk),
                    "record_id": str(record_id),
                    "record_sub_id": str(record_sub_id) if record_sub_id is not None else None,
                    "value": value,
                    "severity": target.severity,
                    "label": target.label,
                }
            )

    # ERROR を先に見せる。作業の優先順がそのまま並び順になる
    items.sort(key=lambda item: (0 if item["severity"] == "ERROR" else 1, item["table"]))

    return {
        "items": items,
        "total": total,
        "returned": len(items),
        "truncated": total > len(items),
        "by_severity": counts,
        "language": language,
    }


__all__ = [
    "METHODS",
    "METHOD_FIELD_VALUE",
    "METHOD_RECORD_ID",
    "MISSING_LIMIT",
    "READING_LANGUAGE",
    "ReadingTarget",
    "delete_reading",
    "list_readings",
    "missing_readings",
    "reading_targets",
    "target_missing_counts",
    "upsert_reading",
]
