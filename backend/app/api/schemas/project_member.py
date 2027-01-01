"""ProjectMember のスキーマ（複数事業者対応 / 設計書 E-11）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.api.schemas.project import ActorRef
from app.models.project_member import PROJECT_ROLES


class ProjectMemberRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    user: ActorRef
    role: str
    created_at: datetime
    updated_at: datetime
    version: int


class ProjectMemberCreate(BaseModel):
    user_id: int
    role: str = Field(description=f"{', '.join(PROJECT_ROLES)} のいずれか")


class ProjectMemberUpdate(BaseModel):
    version: int = Field(description="楽観的ロック用。取得時の version を送る")
    role: str = Field(description=f"{', '.join(PROJECT_ROLES)} のいずれか")
