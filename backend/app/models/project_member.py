"""Project への所属（複数事業者対応 / 設計書 E-11）。

**システム管理者（`User.is_system_admin`）も、Project のデータ本体へアクセスするには
この表の所属行が必要である。** システム管理者は Project の一覧・メタデータ・
メンバー管理を所属なしで行えるが、Dataset / GTFS / Job / 差分 / 監査ログ等は
所属行がある Project だけに限る（`project_scope.can_access_project_data`）。

`role` はグローバルな `User.role` とは別の語彙（`owner`/`editor`/`viewer`）に
する。**`admin` という文字列を使わない。** ここに `admin` があると、将来誰かが
`permissions_for()` をこの値へそのまま（`PROJECT_SCOPED_PERMISSIONS` との積を
取らずに）呼んでしまい、`MANAGE_USERS` 等のグローバル権限まで返してしまう
事故を招く。権限への読み替えは `app/security/project_scope.py` の中だけで行う。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.mixins import ActorMixin, TimestampMixin, VersionMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.user import User

PROJECT_ROLES = ("owner", "editor", "viewer")


class ProjectMember(Base, TimestampMixin, VersionMixin, ActorMixin):
    __tablename__ = "project_members"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)

    project: Mapped[Project] = relationship(back_populates="members")
    user: Mapped[User] = relationship(foreign_keys=[user_id])

    __table_args__ = (
        CheckConstraint(f"role IN {PROJECT_ROLES}", name="role_valid"),
        # 1 ユーザー・1 Project につき 1 行（役割は上書きで変える。履歴は残さない）
        UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),
        # 「このユーザーはどの Project に属するか」の逆引き（project_scope.py）
        Index("ix_project_members_user_id", "user_id"),
    )

    def __repr__(self) -> str:
        return (
            f"<ProjectMember project_id={self.project_id} "
            f"user_id={self.user_id} role={self.role!r}>"
        )
