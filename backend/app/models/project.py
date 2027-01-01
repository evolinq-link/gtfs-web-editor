"""Project（設計書 E-3）。

Project は Dataset の入れ物であり、事業者や案件の単位になる。Dataset は M2 で
追加する。Project 削除で Dataset を巻き込まないよう、`datasets.project_id` は
`ON DELETE RESTRICT` にする予定である（M2）。

`ProjectAgencyProfile`（事業者情報 / 設計書 E-10）を 1:0..1 で持つ。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.mixins import ActorMixin, TimestampMixin, VersionMixin

if TYPE_CHECKING:
    from app.models.dataset import Dataset
    from app.models.project_member import ProjectMember
    from app.models.user import User

# 料金プラン。役割(owner/editor/viewer)とは独立な軸で、その Project で
# どの機能が有効かを決める（`app/security/plan_features.py` 参照）。
PROJECT_PLANS = ("free", "basic")


class Project(Base, TimestampMixin, VersionMixin, ActorMixin):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)

    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 新規行は free が既定。既存 Project は移行時に一括で basic にする
    # （マイグレーション `0015_project_plan.py` 参照 — 導入時点で使えていた
    # 機能を締め出さないため）。
    plan: Mapped[str] = mapped_column(
        String(16), nullable=False, default="free", server_default=text("'free'")
    )

    creator: Mapped[User | None] = relationship(
        back_populates="projects",
        foreign_keys="Project.created_by",
        viewonly=True,
    )
    # Project 削除で Dataset を巻き込まない（ON DELETE RESTRICT）。
    # cascade を指定しないのは意図的である（要件16）。
    datasets: Mapped[list[Dataset]] = relationship(back_populates="project")

    agency_profile: Mapped[ProjectAgencyProfile | None] = relationship(
        back_populates="project", cascade="all, delete-orphan", uselist=False
    )
    # 複数事業者対応（設計書 E-11）。システム管理者はここを経由しないので、
    # 空のままでも Project へアクセスできる（`project_scope.py` 参照）。
    members: Mapped[list[ProjectMember]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )

    __table_args__ = (CheckConstraint(f"plan IN {PROJECT_PLANS}", name="plan_valid"),)

    def __repr__(self) -> str:
        return f"<Project id={self.id} name={self.name!r}>"


class ProjectAgencyProfile(Base, TimestampMixin, VersionMixin, ActorMixin):
    """事業者情報（設計書 E-10）。**新規作成の初期値であって、フィードの真実ではない。**

    同じ事業者名・URL・法人番号を、1 つのフィードの中で最大 4 回
    （`agency` / `feed_info` / `attributions` / `jp_agency_info`）打つことになり、
    ダイヤ改正で Dataset を作り直せばまた同じ回数打つ。ここに 1 度入れておけば
    新規行の初期値として出せる。

    **フィードのデータと繋がない（種であって参照ではない）。** ここを直したときに
    既存の Dataset の中身が黙って変わると、公開済みのフィードが勝手に書き換わる。
    値の真実は各 Dataset の行にあり、この表は入力を省くためだけに存在する。

    `project_id` を主キーにして 1 対 1 を強制する（`jp_agency_info` と同じ手口）。
    """

    __tablename__ = "project_agency_profiles"

    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )

    # --- agency.txt へ入る値 ---------------------------------------------------
    # 日本では法人番号（13 桁）を使う慣行がある。**機械で採番できない値**なので
    # （`id_suggest_service` は 13 桁の数字を延長しない）ここで持つ価値が大きい
    agency_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    agency_fare_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- feed_info.txt へ入る値 ------------------------------------------------
    # **事業者と公開者は別のことがある**（自治体が事業者のデータを公開する等）。
    # 空なら事業者の値を使う
    publisher_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    publisher_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- agency_jp.txt（旧版）へ入る値 -----------------------------------------
    official_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    zip_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    president_pos: Mapped[str | None] = mapped_column(Text, nullable=True)
    president_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    project: Mapped[Project] = relationship(back_populates="agency_profile")

    def __repr__(self) -> str:
        return f"<ProjectAgencyProfile project_id={self.project_id} name={self.agency_name!r}>"
