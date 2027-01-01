"""差分（Diff）の作成・持ち運び・適用（設計書 E-8 / API 設計 9章 / 要件25）。

**同じ修正を 2 度入れさせない。** ダイヤ改正で Dataset を作り直すと、前の
Dataset で直した内容（停留所名の誤り、行先の変更）を再び手で入れることになる。
編集を差分として取り出し、別 Dataset へ適用できるようにする。

## 4 つの判断

**1. 差分は監査ログから組み立てる。** 編集のたびに差分を書く仕組みにすると、
記録の二重管理になる（片方だけ失敗する経路が生まれる）。監査ログは要件26 で
全書き込みに残す決まりなので、**それが唯一の真実**である。

**2. `record_key` は GTFS の自然キー。** 内部 pk では別 Dataset で意味を持たない。
適用時に自然キーから pk を解決し、解決できなければその entry を失敗として残す。

**3. 適用の前に必ず試す**（`dry_run`）。何件適用できて何件できないかを先に示す。
「適用してみたら途中で止まった」を作らない。

**4. 適用したら必ず検査する**（要件25）。差分の適用は複数行に触るので、
壊れていないことをその場で確かめる。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.errors import AppError, NotFoundError, ValidationError
from app.gtfs.spec.types import FileSpec
from app.gtfs.tables import TABLES, TableInfo
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.diff import DiffEntry, DiffSet
from app.models.operations import AuditLog
from app.models.project_member import ProjectMember
from app.models.user import User
from app.services import audit_service, dataset_service, gtfs_read_service, gtfs_write_service

logger = get_logger(__name__)

FORMAT_VERSION = "1.0"

# 差分の対象にするテーブル。**編集できる表だけ**を見る（`shape_points` は
# Shape Editor が置き換える単位で扱うので、行単位の差分にしない）
DIFFABLE_ACTIONS = ("CREATE", "UPDATE", "DELETE")

# 自然キーを作るときに使う列。GTFS ID を持たない表は親＋順序で識別する。
COMPOSITE_KEYS: dict[str, tuple[str, ...]] = {
    "stop_times": ("trip_id", "stop_sequence"),
    "calendar": ("service_id",),
    "calendar_dates": ("service_id", "date"),
    "frequencies": ("trip_id", "start_time"),
    "fare_rules": ("fare_id", "route_id"),
    "licenses": ("licensed_table_name",),
    "translations": ("table_name", "field_name", "language", "record_id"),
    "jp_agency_info": ("agency_id",),
    "jp_route_info": ("route_id",),
}


@dataclass(slots=True)
class DryRunResult:
    """適用の事前検査（API 設計 9章）。"""

    applicable: bool = True
    total: int = 0
    resolvable: int = 0
    unresolvable: list[dict[str, Any]] = field(default_factory=list)
    base_matches: bool = True
    base_warning: str | None = None


# =============================================================================
# 作成（監査ログから）
# =============================================================================
def create_from_audit(
    session: Session,
    *,
    name: str,
    description: str | None,
    source_dataset: Dataset,
    since: datetime | None = None,
    until: datetime | None = None,
    tables: list[str] | None = None,
    actor: User,
) -> DiffSet:
    """期間とテーブルを指定して監査ログから差分を組み立てる。

    **同じ行への複数回の編集は 1 つにまとめる。** 「A → B → C」と直した履歴を
    3 エントリにすると、適用先で中間状態を経由することになる。最初の before と
    最後の after だけを残す（意味は同じで、適用は単純になる）。
    """
    statement = (
        select(AuditLog)
        .where(
            AuditLog.dataset_id == source_dataset.id,
            AuditLog.action.in_(DIFFABLE_ACTIONS),
            AuditLog.entity_type.is_not(None),
        )
        .order_by(AuditLog.created_at, AuditLog.id)
    )
    if since is not None:
        statement = statement.where(AuditLog.created_at >= since)
    if until is not None:
        statement = statement.where(AuditLog.created_at <= until)
    if tables:
        statement = statement.where(AuditLog.entity_type.in_(tables))

    # (テーブル, 自然キー) → まとめた 1 エントリ
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []

    for log in session.scalars(statement):
        table = log.entity_type or ""
        info = TABLES.get(table)
        if info is None:
            continue  # GTFS の表以外（Export / Project など）は差分にしない

        key = _record_key(info, log)
        if key is None:
            continue
        identity = (table, json.dumps(key, sort_keys=True, ensure_ascii=False))

        if identity not in merged:
            merged[identity] = {
                "table": table,
                "record_key": key,
                "operation": log.action,
                "before": log.before_data,
                "after": log.after_data,
            }
            order.append(identity)
            continue

        # 2 回目以降は「最初の before」と「最後の after」を採る
        current = merged[identity]
        current["after"] = log.after_data
        current["operation"] = _merge_operation(current["operation"], log.action)
        if current["operation"] is None:
            # 作って消した行は差分にならない（適用先に何も残さない）
            del merged[identity]
            order.remove(identity)

    diff_set = DiffSet(
        name=name,
        description=description,
        source_dataset_id=source_dataset.id,
        base_dataset_sha256=fingerprint(session, source_dataset),
        status="open",
        format_version=FORMAT_VERSION,
        created_by=actor.id,
    )
    session.add(diff_set)
    session.flush()

    for seq, identity in enumerate(order, start=1):
        item = merged[identity]
        session.add(
            DiffEntry(
                diff_set_id=diff_set.id,
                seq=seq,
                table_name=item["table"],
                operation="INSERT" if item["operation"] == "CREATE" else item["operation"],
                record_key=item["record_key"],
                before_data=item["before"],
                after_data=item["after"],
            )
        )
    diff_set.entry_count = len(order)
    session.flush()

    audit_service.record(
        session,
        action="CREATE",
        actor=actor,
        dataset=source_dataset,
        entity_type="diff_sets",
        entity_id=diff_set.id,
        summary=f"差分を作成（{diff_set.entry_count} 件 / 元: {source_dataset.name}）",
    )
    logger.info(
        "diff set created",
        extra={"extra_fields": {"diff_set_id": diff_set.id, "entries": diff_set.entry_count}},
    )
    return diff_set


def _merge_operation(first: str, latest: str) -> str | None:
    """同じ行への操作をまとめる。`None` は「差分にならない」。"""
    if first == "CREATE" and latest == "DELETE":
        return None  # 作って消した
    if first == "CREATE":
        return "CREATE"  # 作って直した → 作成として扱う
    if latest == "DELETE":
        return "DELETE"
    return "UPDATE"


def _record_key(info: TableInfo, log: AuditLog) -> dict[str, Any] | None:
    """監査ログから GTFS の自然キーを組み立てる。

    **内部 pk を使わない**（設計書 E-8）。スナップショットに必要な列が無ければ
    差分にできないので `None` を返す（黙って壊れた差分を作らない）。
    """
    snapshot = log.after_data or log.before_data or {}
    columns = COMPOSITE_KEYS.get(info.name)

    if columns is None:
        gtfs_id = info.gtfs_id_attr
        if gtfs_id is None:
            return None
        value = snapshot.get(gtfs_id) or log.entity_gtfs_id
        return None if value is None else {gtfs_id: value}

    key: dict[str, Any] = {}
    for column in columns:
        value = snapshot.get(column)
        # 参照列は展開形（`{"pk":…, "trip_id":"T1"}`）で入っている
        if isinstance(value, dict):
            value = value.get(column) or value.get("stop_id") or value.get("trip_id")
        if value is None:
            return None
        key[column] = value
    return key


def fingerprint(session: Session, dataset: Dataset) -> str:
    """Dataset の内容の指紋。**適用先が別物かを見るためだけに使う。**

    行数の組み合わせから作る。完全な同一性ではないが、「まったく別のフィードへ
    当てようとしている」ことは検出できる（Export の sha256 と違い、編集のたびに
    全行を読み直さない）。
    """
    counts = dataset.row_counts if isinstance(dataset.row_counts, dict) else {}
    payload = json.dumps({key: counts[key] for key in sorted(counts)}, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# =============================================================================
# 取得・削除
# =============================================================================
def get_diff_set(session: Session, diff_set_id: int) -> DiffSet:
    diff_set = session.get(DiffSet, diff_set_id)
    if diff_set is None:
        raise NotFoundError("差分が見つかりません。")
    return diff_set


def list_diff_sets(session: Session, *, user: User, limit: int = 100) -> list[DiffSet]:
    """差分の一覧。**複数事業者対応**: システム管理者以外は、由来の Dataset が
    所属する Project にアクセスできるものだけに絞る（SQL の段階で絞り、
    行ごとの Python チェックにしない）。

    由来の Dataset が消えた差分（`source_dataset_id IS NULL`）は、どの
    事業者のものか分からないため、システム管理者以外には見せない。
    """
    statement = select(DiffSet).order_by(DiffSet.created_at.desc()).limit(limit)
    accessible_projects = select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
    accessible_datasets = select(Dataset.id).where(Dataset.project_id.in_(accessible_projects))
    if user.is_system_admin:
        statement = statement.where(
            or_(
                DiffSet.source_dataset_id.is_(None),
                DiffSet.source_dataset_id.in_(accessible_datasets),
            )
        )
    else:
        statement = statement.where(DiffSet.source_dataset_id.in_(accessible_datasets))
    return list(session.scalars(statement))


def list_entries(session: Session, diff_set_id: int) -> list[DiffEntry]:
    get_diff_set(session, diff_set_id)
    return list(
        session.scalars(
            select(DiffEntry).where(DiffEntry.diff_set_id == diff_set_id).order_by(DiffEntry.seq)
        )
    )


def delete_diff_set(session: Session, diff_set_id: int, *, actor: User) -> None:
    diff_set = get_diff_set(session, diff_set_id)
    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        entity_type="diff_sets",
        entity_id=diff_set.id,
        summary=f"差分を削除（{diff_set.name}）",
    )
    session.delete(diff_set)
    session.flush()


# =============================================================================
# JSON として持ち運ぶ（要件25）
# =============================================================================
def to_json(session: Session, diff_set: DiffSet) -> dict[str, Any]:
    """要件25 の形式。**別インスタンスへ渡せる形にする。**"""
    source = (
        session.get(Dataset, diff_set.source_dataset_id) if diff_set.source_dataset_id else None
    )
    entries = list_entries(session, diff_set.id)

    if diff_set.status == "open":
        diff_set.status = "exported"
        session.flush()

    return {
        "format_version": diff_set.format_version,
        "name": diff_set.name,
        "description": diff_set.description,
        "source": {
            "dataset_name": source.name if source else None,
            "gtfs_jp_version": source.gtfs_jp_version if source else None,
            "base_sha256": diff_set.base_dataset_sha256,
        },
        "entries": [
            {
                "seq": entry.seq,
                "table": entry.table_name,
                "operation": entry.operation,
                "record_key": entry.record_key,
                "before": entry.before_data,
                "after": entry.after_data,
            }
            for entry in entries
        ],
    }


def from_json(session: Session, payload: dict[str, Any], *, actor: User) -> DiffSet:
    """JSON から差分を取り込む。**未知の形式は受け取らない。**"""
    version = str(payload.get("format_version") or "")
    if version != FORMAT_VERSION:
        raise ValidationError(
            f"対応していない形式です（format_version={version or '不明'}）。",
            details={"field": "format_version", "supported": FORMAT_VERSION},
        )
    raw_entries = payload.get("entries")
    if not isinstance(raw_entries, list) or not raw_entries:
        raise ValidationError("entries が空です。", details={"field": "entries"})

    source = payload.get("source") or {}
    diff_set = DiffSet(
        name=str(payload.get("name") or "取り込んだ差分"),
        description=payload.get("description"),
        base_dataset_sha256=source.get("base_sha256"),
        status="open",
        format_version=FORMAT_VERSION,
        created_by=actor.id,
    )
    session.add(diff_set)
    session.flush()

    for index, item in enumerate(raw_entries, start=1):
        table = str(item.get("table") or "")
        operation = str(item.get("operation") or "")
        if table not in TABLES or operation not in ("INSERT", "UPDATE", "DELETE"):
            raise ValidationError(
                f"{index} 件目のエントリが不正です（table={table} operation={operation}）。",
                details={"seq": item.get("seq"), "table": table, "operation": operation},
            )
        session.add(
            DiffEntry(
                diff_set_id=diff_set.id,
                seq=int(item.get("seq") or index),
                table_name=table,
                operation=operation,
                record_key=item.get("record_key") or {},
                before_data=item.get("before"),
                after_data=item.get("after"),
            )
        )
    diff_set.entry_count = len(raw_entries)
    session.flush()

    audit_service.record(
        session,
        action="CREATE",
        actor=actor,
        entity_type="diff_sets",
        entity_id=diff_set.id,
        summary=f"差分を取り込み（{diff_set.entry_count} 件 / {diff_set.name}）",
    )
    return diff_set


# =============================================================================
# 適用
# =============================================================================
def dry_run(session: Session, dataset: Dataset, diff_set: DiffSet) -> DryRunResult:
    """**適用の前に試す。** 何件当てられて何件当てられないかを先に示す。"""
    result = DryRunResult()
    entries = list_entries(session, diff_set.id)
    result.total = len(entries)

    current = fingerprint(session, dataset)
    if diff_set.base_dataset_sha256 and diff_set.base_dataset_sha256 != current:
        result.base_matches = False
        result.base_warning = (
            "この差分は別の内容の Dataset に対して作られています。"
            "当てる前に対象を確認してください。"
        )

    for entry in entries:
        problem = _resolve_problem(session, dataset, entry)
        if problem is None:
            result.resolvable += 1
        else:
            result.unresolvable.append(problem)

    result.applicable = not result.unresolvable
    return result


def _resolve_problem(session: Session, dataset: Dataset, entry: DiffEntry) -> dict[str, Any] | None:
    """当てられない理由。当てられるなら `None`。"""
    info = TABLES.get(entry.table_name)
    if info is None:
        return _problem(
            entry, "UNKNOWN_TABLE", f"{entry.table_name} は扱えるテーブルではありません。"
        )

    row = _find_row(session, dataset, info, entry.record_key)

    if entry.operation == "INSERT":
        if row is not None:
            return _problem(entry, "ALREADY_EXISTS", "同じキーの行が既にあります。")
        return _parent_problem(session, dataset, entry, info)

    if row is None:
        return _problem(entry, "RECORD_NOT_FOUND", "対象の行がこの Dataset にありません。")
    return None


def _parent_problem(
    session: Session, dataset: Dataset, entry: DiffEntry, info: TableInfo
) -> dict[str, Any] | None:
    """作成のとき、親（参照先）が居るか。"""
    for column, value in entry.record_key.items():
        for reference in info.references:
            if reference.field != column:
                continue
            target = TABLES[reference.table]
            if _find_row(session, dataset, target, {column: value}) is None:
                return _problem(
                    entry,
                    "PARENT_NOT_FOUND",
                    f"{column} '{value}' がこの Dataset に存在しません。",
                )
    return None


def _problem(entry: DiffEntry, reason: str, message: str) -> dict[str, Any]:
    return {
        "seq": entry.seq,
        "table": entry.table_name,
        "reason": reason,
        "record_key": entry.record_key,
        "message": message,
    }


def _find_row(
    session: Session, dataset: Dataset, info: TableInfo, key: dict[str, Any]
) -> Any | None:
    """自然キーから行を引く（設計書 E-8 の「適用時に pk を解決する」）。"""
    model = info.model
    statement = select(model)

    if hasattr(model, "dataset_id"):
        statement = statement.where(model.dataset_id == dataset.id)
    elif info.parent_attr and info.parent_table:
        parent = TABLES[info.parent_table]
        statement = statement.join(
            parent.model, getattr(parent.model, parent.pk_attr) == getattr(model, info.parent_attr)
        ).where(parent.model.dataset_id == dataset.id)

    for column, value in key.items():
        reference = next((item for item in info.references if item.field == column), None)
        if reference is not None:
            target = TABLES[reference.table]
            parent_row = _find_row(session, dataset, target, {column: value})
            if parent_row is None:
                return None
            statement = statement.where(
                getattr(model, reference.attr) == getattr(parent_row, target.pk_attr)
            )
            continue

        if info.parent_attr and info.parent_table and column not in _model_columns(model):
            # 親の GTFS ID（`stop_times` の `trip_id`）で絞る
            parent = TABLES[info.parent_table]
            parent_row = _find_row(session, dataset, parent, {column: value})
            if parent_row is None:
                return None
            statement = statement.where(
                getattr(model, info.parent_attr) == getattr(parent_row, parent.pk_attr)
            )
            continue

        column_attr = getattr(model, column, None)
        if column_attr is None:
            return None
        statement = statement.where(column_attr == value)

    return session.scalars(statement.limit(1)).first()


def _model_columns(model: Any) -> set[str]:
    return {column.key for column in model.__table__.columns}


def apply_diff(
    session: Session,
    dataset: Dataset,
    diff_set: DiffSet,
    *,
    force: bool = False,
    actor: User,
) -> dict[str, Any]:
    """差分を当てる。**当てた後で必ず検査する**（要件25）。"""
    from app.services import validation_service

    dataset_service.ensure_editable(dataset)

    check = dry_run(session, dataset, diff_set)
    if not check.applicable and not force:
        raise ValidationError(
            f"当てられないエントリが {len(check.unresolvable)} 件あります。",
            code="DIFF_APPLY_FAILED",
            details={"entries": check.unresolvable[:20], "summary": {"total": check.total}},
        )

    applied = 0
    failed: list[dict[str, Any]] = []

    for entry in list_entries(session, diff_set.id):
        # **1 件の失敗で全部を巻き戻さない。** SAVEPOINT にして、失敗した entry
        # だけを戻す（`session.rollback()` だと成功した分まで消える）
        savepoint = session.begin_nested()
        try:
            _apply_entry(session, dataset, entry, actor=actor)
            savepoint.commit()
            entry.applied_at = datetime.now(UTC)
            entry.apply_error = None
            applied += 1
        except Exception as exc:
            savepoint.rollback()
            if isinstance(exc, AppError):
                message = exc.message
            else:
                message = "差分の適用中に予期しないエラーが発生しました。"
                logger.exception(
                    "diff entry apply failed",
                    extra={"extra_fields": {"diff_set_id": diff_set.id, "seq": entry.seq}},
                )
            entry.apply_error = message
            failed.append(_problem(entry, "APPLY_FAILED", entry.apply_error))
        session.flush()

    diff_set.status = "applied" if not failed else "failed"
    session.flush()

    run = validation_service.validate_dataset(session, dataset, trigger="diff_apply")

    audit_service.record(
        session,
        action="APPLY_DIFF",
        actor=actor,
        dataset=dataset,
        entity_type="diff_sets",
        entity_id=diff_set.id,
        summary=f"差分を適用（成功 {applied} 件 / 失敗 {len(failed)} 件 / {diff_set.name}）",
        after={"applied": applied, "failed": len(failed)},
    )

    return {
        "applied": applied,
        "failed": failed,
        "validation_run_id": run.id,
        "error_count": run.error_count,
    }


def _apply_entry(session: Session, dataset: Dataset, entry: DiffEntry, *, actor: User) -> None:
    info = TABLES[entry.table_name]
    row = _find_row(session, dataset, info, entry.record_key)

    if entry.operation == "DELETE":
        if row is None:
            raise ValueError("対象の行がありません。")
        version = getattr(row, "version", None)
        if info.name == "stop_times":
            version = _stop_time_parent_version(session, row, {})
        gtfs_write_service.delete_row(
            session,
            dataset,
            info.name,
            getattr(row, info.pk_attr),
            version=version,
            cascade=set(),
            actor=actor,
        )
        return

    _, resolver = gtfs_read_service.resolve_table(dataset, info.name)
    payload = _writable_payload(info, resolver.file_spec, entry.after_data or {}, entry.record_key)
    _resolve_references(session, dataset, info, payload)

    if entry.operation == "INSERT":
        if info.name == "stop_times":
            payload["version"] = _stop_time_parent_version(session, None, payload)
        gtfs_write_service.create_row(session, dataset, info.name, payload, actor=actor)
        return

    if row is None:
        raise ValueError("対象の行がありません。")
    if info.name == "stop_times":
        payload["version"] = _stop_time_parent_version(session, row, payload)
    else:
        payload["version"] = getattr(row, "version", None)
    gtfs_write_service.update_row(
        session, dataset, info.name, getattr(row, info.pk_attr), payload, actor=actor
    )


def _stop_time_parent_version(
    session: Session, row: Any | None, payload: dict[str, Any]
) -> int | None:
    """差分適用で stop_times を書くときの、親 Trip の現在の version。

    `stop_times` は親 Trip の version を必須にするようになったため、
    差分適用の内部経路でも同じく最新の親 version を送る。
    """
    trip_pk = getattr(row, "trip_pk", None) if row is not None else payload.get("trip_id_pk")
    if trip_pk is None:
        return None
    trip_info = TABLES["trips"]
    trip = session.scalars(
        select(trip_info.model)
        .where(getattr(trip_info.model, trip_info.pk_attr) == trip_pk)
        .execution_options(populate_existing=True)
    ).first()
    version = getattr(trip, "version", None) if trip is not None else None
    return int(version) if isinstance(version, int) else None


def _resolve_references(
    session: Session, dataset: Dataset, info: TableInfo, payload: dict[str, Any]
) -> None:
    """参照列を**適用先の内部 pk** へ置き換える。

    差分は GTFS ID で参照を持つ（別 Dataset へ運ぶため）。一方で書き込みは
    `<列名>_pk` を要求する（`resolve_input`。ID の文字列を渡すと 422 になる）。
    ここが**差分と編集の境目**なので、この 1 箇所で変換する。

    参照先が適用先に無ければ失敗させる。黙って NULL を入れると、参照を
    失った行が「適用できた」ことになってしまう。
    """
    from app.gtfs.tables import all_references

    for reference in all_references(info):
        if reference.field not in payload:
            continue
        value = payload.pop(reference.field)
        if value in (None, ""):
            payload[f"{reference.field}_pk"] = None
            continue

        target = TABLES[reference.table]
        key = target.gtfs_id_attr
        if key is None:
            continue
        row = _find_row(session, dataset, target, {key: value})
        if row is None:
            raise ValueError(f"{reference.field} '{value}' がこの Dataset にありません。")
        payload[f"{reference.field}_pk"] = getattr(row, target.pk_attr)


def _writable_payload(
    info: TableInfo, file_spec: FileSpec, snapshot: dict[str, Any], key: dict[str, Any]
) -> dict[str, Any]:
    """スナップショットを書き込み用の payload へ。

    **参照は展開形で入っている**（`{"pk":…, "stop_id":"S1"}`）。内部 pk は
    適用先で違うので落とし、**GTFS ID を `<列名>` として渡す**（`resolve_input`
    が解決する）。`pk` / `version` のような内部列も落とす。

    **編集不可の集計列（`shapes.trip_count` 等）も落とす。** スナップショット
    は監査ログ用に一覧と同じ形（`gtfs_repository.serialize_rows`）で作るため、
    集計列が混ざる。`resolve_input` はそれを「編集できない列」として拒否する
    ため、ここで先に除いておかないと差分の適用そのものが必ず失敗する。
    """
    skip = {"pk", "version", "readings", "created_at", "updated_at", "extra_fields"}
    fields = file_spec.field_map()
    payload: dict[str, Any] = {}

    for column, value in snapshot.items():
        if column in skip or column.endswith("_pk") or column.startswith("raw_"):
            continue
        spec = fields.get(column)
        if spec is not None and not spec.editable:
            continue
        if isinstance(value, dict):
            # 参照の展開形。GTFS ID だけを取り出す
            reference = next((item for item in info.references if item.field == column), None)
            target = TABLES[reference.table] if reference else None
            gtfs_id = target.gtfs_id_attr if target else None
            resolved = value.get(gtfs_id) if gtfs_id else None
            if resolved is not None:
                payload[column] = resolved
            continue
        payload[column] = value

    # キーは必ず含める（スナップショットに無い場合の保険）
    for column, value in key.items():
        payload.setdefault(column, value)
    return payload


__all__ = [
    "DryRunResult",
    "apply_diff",
    "create_from_audit",
    "delete_diff_set",
    "dry_run",
    "from_json",
    "get_diff_set",
    "list_diff_sets",
    "list_entries",
    "to_json",
]
