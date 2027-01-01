"""Dataset と、そのファイル構成（設計書 E-3 / E-4）。

Dataset は「1 つの GTFS フィード」に相当する。GTFS の全テーブルは
`dataset_id` を持ち、Dataset 単位で完全に分離される（要件5）。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.mixins import ActorMixin, TimestampMixin, VersionMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.user import User
    from app.models.validation import ValidationRun

# 設計書 E-3 の status。遷移は E-3 の状態遷移図に従う。
DATASET_STATUSES = (
    "created",
    "importing",
    "ready",
    "validation_error",
    "editing",
    "archived",
    "import_failed",
)

# `copy` は他 Dataset の複製（設計書 E-11）。出自は copied_from_dataset_id に持つ
SOURCE_TYPES = ("upload", "url", "repository", "copy")

# 改正サイクルの中での位置づけ。**任意**（NULL = 未設定・単発の取り込み等）。
# 同じ Project 内に複数 Dataset がある場合に「どれが今の改正の前後か」を
# 一目で分けるためのラベルで、挙動は変えない（改正差分の比較先選択などを
# 補助する表示専用の情報）。
REVISION_ROLES = ("current", "pre_revision", "post_revision")

# 取り込み元の仕様版（設計書 A-5-0）。判定ロジックは G-1。
GTFS_JP_VERSIONS = ("jp_1", "jp_2", "jp_3", "jp_4", "international", "unknown")

VALIDATION_PROFILES = ("gtfs_jp_4", "gtfs_jp_3", "international")

EXPORT_TARGET_SPECS = ("gtfs_jp_4", "gtfs_jp_3", "as_imported", "international")


class Dataset(Base, TimestampMixin, VersionMixin, ActorMixin):
    __tablename__ = "datasets"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)

    project_id: Mapped[int] = mapped_column(
        BigInteger,
        # Project 削除で Dataset を巻き込まない（要件16 / 設計書 E-3）
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_repository_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 現行 / 改正前 / 改正後（任意）。取り込み元がリポジトリかどうかに関わらず
    # 設定できる（複製・アップロードでも改正サイクルの管理に使えるため）。
    revision_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # 複製元（`source_type='copy'`）。**元を消しても複製は残る**（SET NULL）
    copied_from_dataset_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="SET NULL"), nullable=True
    )

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="created", server_default=text("'created'")
    )

    imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # フィードの有効期間。Import 時に feed_info と calendar から導出する。
    feed_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    feed_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # 最後に期限切れ警告メールを送った時点の feed_end_date
    # （`app/services/feed_expiry_service.py`）。feed_end_date と一致する間は
    # 送らない。再取り込みで feed_end_date が変われば自動的に未警告へ戻る。
    expiry_warning_sent_for_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # --- 原本 ZIP（要件40）---------------------------------------------------
    # Tier D のファイル（Flex 等）は原本からしか Export できないため、
    # 原本の有無が機能の可否に直結する（設計書 D-15）。
    original_filename: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    original_file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # ERROR があっても閲覧できるようにするためのフラグ（要件12）
    is_readonly: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    # --- 仕様の版（設計書 A-5-6）---------------------------------------------
    # 版が混在する前提のため、**Dataset 単位の設定が主たる制御**であり、
    # app_settings のグローバル値は新規 Import 時の既定値にすぎない。
    gtfs_jp_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    validation_profile: Mapped[str | None] = mapped_column(String(20), nullable=True)
    export_target_spec: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # GTFS-JP 4.0 の fare_attributes.txt は「本仕様では表現できない複雑な運賃のみ」
    # の場合だけ作成不要（8.2）。データから自動判定できないため、利用者が明示する。
    fare_attributes_exempt: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    # Tier D のファイルを含むか。Export 時の警告と FLEX_NOT_VALIDATED の根拠。
    has_passthrough_extensions: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    # validation_runs.dataset_id との循環参照になる。
    # `use_alter=True` にすると、CREATE TABLE では FK を張らず後から
    # ALTER TABLE で追加するため、テーブル作成順の制約が解ける。
    latest_validation_run_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "validation_runs.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_datasets_latest_validation_run_id",
        ),
        nullable=True,
    )

    # テーブル別の行数キャッシュ（設計書 E-3）。
    # stop_times の COUNT(*) は数百万行で数百 ms〜秒かかり、一覧の総件数表示で
    # 毎回実行できない。編集で差分更新し、Validation 実行時に再同期する。
    row_counts: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    project: Mapped[Project] = relationship(back_populates="datasets")
    # 作成者。API 応答では `created_by` として展開して返す（API 設計 6-1）。
    # FK 列（created_by）とは別に、表示用のオブジェクトを引くための関係。
    creator: Mapped[User | None] = relationship(foreign_keys="Dataset.created_by", viewonly=True)
    files: Mapped[list[DatasetFile]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan", passive_deletes=True
    )
    latest_validation_run: Mapped[ValidationRun | None] = relationship(
        foreign_keys=[latest_validation_run_id], post_update=True
    )

    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_datasets_project_id_name"),
        CheckConstraint(f"status IN {DATASET_STATUSES}", name="status_valid"),
        CheckConstraint(f"source_type IN {SOURCE_TYPES}", name="source_type_valid"),
        CheckConstraint(
            f"revision_role IS NULL OR revision_role IN {REVISION_ROLES}",
            name="revision_role_valid",
        ),
        CheckConstraint(
            f"gtfs_jp_version IS NULL OR gtfs_jp_version IN {GTFS_JP_VERSIONS}",
            name="gtfs_jp_version_valid",
        ),
        CheckConstraint(
            f"validation_profile IS NULL OR validation_profile IN {VALIDATION_PROFILES}",
            name="validation_profile_valid",
        ),
        CheckConstraint(
            f"export_target_spec IS NULL OR export_target_spec IN {EXPORT_TARGET_SPECS}",
            name="export_target_spec_valid",
        ),
        CheckConstraint(
            "feed_end_date IS NULL OR feed_start_date IS NULL OR feed_end_date >= feed_start_date",
            name="feed_period_ordered",
        ),
        Index("ix_datasets_project_id_status", "project_id", "status"),
    )

    def __repr__(self) -> str:
        return f"<Dataset id={self.id} name={self.name!r} status={self.status}>"


class DatasetFile(Base):
    """取り込んだ ZIP のファイル構成（設計書 E-4）。

    **ラウンドトリップ（要件28）の鍵になるテーブルである。**
    「どのファイルが存在し、各ファイルの列がどの順で並んでいたか」を記録し、
    Export で復元する。これが無いと列順も未知列も再現できない。
    """

    __tablename__ = "dataset_files"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )

    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    present: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # spec に定義があるか。false なら Tier D（原本 ZIP から素通しする）。
    recognized: Mapped[bool] = mapped_column(Boolean, nullable=False)

    # **元の列順そのまま。** Export の列並びはこれを基準にする。
    header_columns: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default="{}"
    )
    # extra_fields へ退避した列名。Export で元の位置へ戻すために使う。
    unknown_columns: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default="{}"
    )

    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    byte_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    encoding: Mapped[str | None] = mapped_column(String(32), nullable=True)
    newline: Mapped[str | None] = mapped_column(String(8), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    dataset: Mapped[Dataset] = relationship(back_populates="files")

    __table_args__ = (
        UniqueConstraint("dataset_id", "filename", name="uq_dataset_files_dataset_id_filename"),
        CheckConstraint("newline IS NULL OR newline IN ('LF', 'CRLF')", name="newline_valid"),
    )

    def __repr__(self) -> str:
        return f"<DatasetFile dataset_id={self.dataset_id} filename={self.filename!r}>"
