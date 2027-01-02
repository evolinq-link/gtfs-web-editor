"""AuditLog 閲覧のスキーマ（要件26 / 設計書 E-7・E-11）。

一覧では summary だけを返す。before_data/after_data は数百 KB になりうるため
含めない（`app/models/operations.py::AuditLog` の設計コメントと同じ方針）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.api.schemas.project import ActorRef


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user: ActorRef | None = None
    dataset_id: int | None
    dataset_name_snapshot: str | None
    project_id: int | None
    action: str
    entity_type: str | None
    entity_id: int | None
    entity_gtfs_id: str | None
    summary: str | None
    # 一覧で 1 行に要約する変更差分（旧 → 新）。大きな JSON は返さない。
    diff: str | None = None
    created_at: datetime
