"""操作履歴の記録（要件26 / 設計書 E-7）。

**書き込みはここだけを通す。** HTTP からは読めるだけで、書き込み API は
提供しない（API 設計 11章）。
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.logging import get_request_id
from app.models.dataset import Dataset
from app.models.operations import AuditLog
from app.models.user import User
from app.repositories import audit_log_repository
from app.repositories.pagination import Page


def list_audit_logs(
    session: Session,
    *,
    project_id: int,
    dataset_id: int | None = None,
    action: str | None = None,
    user_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int,
    page_size: int,
) -> Page[AuditLog]:
    """Project 単位の閲覧（レビュー指摘⑥: `dataset_id` でも絞り込めるようにする）。

    呼び出し側（router）で `RequireProjectViewAudit` を通す — ここでは認可は
    見ない（Repository/Service は認可を持たない、要件51-7）。
    """
    return audit_log_repository.list_by_project(
        session,
        project_id=project_id,
        dataset_id=dataset_id,
        action=action,
        user_id=user_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )


def record(
    session: Session,
    *,
    action: str,
    actor: User | None = None,
    dataset: Dataset | None = None,
    project_id: int | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    entity_gtfs_id: str | None = None,
    summary: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """1 件記録する。

    `dataset_name_snapshot` を必ず埋める。Dataset 削除後も対象名が読める
    ようにするため（`dataset_id` は SET NULL になる）。
    """
    log = AuditLog(
        user_id=actor.id if actor else None,
        dataset_id=dataset.id if dataset else None,
        project_id=project_id or (dataset.project_id if dataset else None),
        dataset_name_snapshot=dataset.name if dataset else None,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_gtfs_id=entity_gtfs_id,
        summary=summary,
        before_data=_json_safe(before),
        after_data=_json_safe(after),
        request_id=get_request_id(),
        ip_address=ip_address,
    )
    session.add(log)
    session.flush()
    return log


_DIFF_SKIP_KEYS = frozenset({"pk", "version", "geom", "created_at", "updated_at"})


def _short_diff_value(value: Any) -> str:
    if value is None:
        return "（空）"
    text = "…" if isinstance(value, (dict, list)) else str(value)
    text = text.replace("\n", " ").strip()
    return text if len(text) <= 28 else text[:27] + "…"


def summarize_diff(log: AuditLog) -> str | None:
    """変更前後の値から「旧 → 新」を 1 行に要約する。"""
    before = log.before_data if isinstance(log.before_data, dict) else {}
    after = log.after_data if isinstance(log.after_data, dict) else {}
    if not before or not after:
        return None
    parts: list[str] = []
    for key in after:
        if key in _DIFF_SKIP_KEYS or key not in before:
            continue
        if before[key] == after[key]:
            continue
        parts.append(
            f"{key}: {_short_diff_value(before[key])} → {_short_diff_value(after[key])}"
        )
        if len(parts) >= 2:
            break
    return " / ".join(parts) if parts else None


def changed_fields(
    before: dict[str, Any], after: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """変わった項目だけの (before, after)。何も変わっていなければ両方とも空。"""
    keys = [key for key in after if before.get(key) != after[key]]
    return {key: before.get(key) for key in keys}, {key: after[key] for key in keys}


def _json_safe(snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    """JSONB へ入れられる形にする。

    **`Decimal` がそのまま来る。** `fare_attributes.price` は NUMERIC なので
    行の内容をそのまま渡すと `Object of type Decimal is not JSON serializable`
    で書き込みに失敗する（運賃の行編集が 500 になっていた）。

    **文字列にする。** `float` にすると `200` が `200.0` になり、監査ログの
    「何がどう変わったか」が原本と違う見え方になる（Export で同じ判断をした）。
    日付・時刻も同様に文字列へ寄せる（読める形で残すのが監査の目的である）。
    """
    if snapshot is None:
        return None

    def convert(value: Any) -> Any:
        if isinstance(value, Decimal):
            return f"{value.normalize():f}"
        if isinstance(value, datetime | date | time):
            return value.isoformat()
        if isinstance(value, dict):
            return {key: convert(item) for key, item in value.items()}
        if isinstance(value, list | tuple):
            return [convert(item) for item in value]
        return value

    return {key: convert(value) for key, value in snapshot.items()}
