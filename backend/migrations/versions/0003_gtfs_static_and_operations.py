"""GTFS Static のテーブルと運用系テーブル

設計書 D（GTFS Static）と E（Application）に対応する。33 テーブル。

Tier A/B（設計書 A-5-1）:
  agency / stops / routes / services / calendar / calendar_dates /
  shapes / shape_points / trips / stop_times / feed_info / frequencies /
  transfers / fare_attributes / fare_rules / translations / attributions /
  pathways / levels

Tier C（GTFS-JP 旧版。Import 互換のため保持 / D-14）:
  jp_agency_info / jp_offices / jp_patterns / jp_route_info

運用系（E-3 〜 E-9）:
  datasets / dataset_files / jobs / audit_logs /
  validation_runs / validation_issues / app_settings

要点:
  - 主キーは GENERATED ALWAYS AS IDENTITY（SERIAL ではない）
  - stops.geom は生成列。緯度経度を編集すれば幾何が自動追従する
  - shapes.geom は表示用キャッシュ（真実は shape_points 側）
  - 参照整合性は ON DELETE RESTRICT で DB に担保させる（要件16）
  - stop_times / shape_points は行数が桁違いなので共通列を持たない
  - audit_logs.dataset_id は CASCADE ではなく SET NULL
    （Dataset 削除の記録が Dataset 削除で消えては監査の意味がない）
  - datasets と validation_runs は相互参照。循環 FK は upgrade() の末尾で
    ALTER TABLE により追加する

Revision ID: 0003
Revises: 0002
Create Date: 2026-08-10 08:28:25.757005

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # autogenerate で生成し、内容を確認済み。
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_app_settings_updated_by"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_app_settings")),
    )
    op.create_table(
        "datasets",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("source_repository_id", sa.String(length=255), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default=sa.text("'created'"), nullable=False
        ),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("feed_start_date", sa.Date(), nullable=True),
        sa.Column("feed_end_date", sa.Date(), nullable=True),
        sa.Column("original_filename", sa.Text(), nullable=True),
        sa.Column("original_file_path", sa.Text(), nullable=True),
        sa.Column("original_file_size", sa.BigInteger(), nullable=True),
        sa.Column("original_file_sha256", sa.String(length=64), nullable=True),
        sa.Column("is_readonly", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("gtfs_jp_version", sa.String(length=20), nullable=True),
        sa.Column("validation_profile", sa.String(length=20), nullable=True),
        sa.Column("export_target_spec", sa.String(length=20), nullable=True),
        sa.Column(
            "has_passthrough_extensions",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("latest_validation_run_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "row_counts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "export_target_spec IS NULL OR export_target_spec IN ('gtfs_jp_4', 'gtfs_jp_3', 'as_imported')",
            name=op.f("ck_datasets_export_target_spec_valid"),
        ),
        sa.CheckConstraint(
            "gtfs_jp_version IS NULL OR gtfs_jp_version IN ('jp_1', 'jp_2', 'jp_3', 'jp_4', 'international', 'unknown')",
            name=op.f("ck_datasets_gtfs_jp_version_valid"),
        ),
        sa.CheckConstraint(
            "source_type IN ('upload', 'url', 'repository', 'export_copy')",
            name=op.f("ck_datasets_source_type_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('created', 'importing', 'ready', 'validation_error', 'editing', 'archived', 'import_failed')",
            name=op.f("ck_datasets_status_valid"),
        ),
        sa.CheckConstraint(
            "validation_profile IS NULL OR validation_profile IN ('gtfs_jp_4', 'gtfs_jp_3', 'international')",
            name=op.f("ck_datasets_validation_profile_valid"),
        ),
        sa.CheckConstraint(
            "feed_end_date IS NULL OR feed_start_date IS NULL OR feed_end_date >= feed_start_date",
            name=op.f("ck_datasets_feed_period_ordered"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_datasets_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["latest_validation_run_id"],
            ["validation_runs.id"],
            name="fk_datasets_latest_validation_run_id",
            ondelete="SET NULL",
            use_alter=True,
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_datasets_project_id"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_datasets_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_datasets")),
        sa.UniqueConstraint("project_id", "name", name="uq_datasets_project_id_name"),
    )
    op.create_index(
        "ix_datasets_project_id_status", "datasets", ["project_id", "status"], unique=False
    )
    op.create_table(
        "agency",
        sa.Column("agency_id", sa.Text(), nullable=True),
        sa.Column("agency_name", sa.Text(), nullable=False),
        sa.Column("agency_url", sa.Text(), nullable=False),
        sa.Column("agency_timezone", sa.Text(), nullable=False),
        sa.Column("agency_lang", sa.Text(), nullable=True),
        sa.Column("agency_phone", sa.Text(), nullable=True),
        sa.Column("agency_fare_url", sa.Text(), nullable=True),
        sa.Column("agency_email", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_agency_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_agency_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_agency_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_agency")),
        sa.UniqueConstraint(
            "dataset_id",
            "agency_id",
            name="uq_agency_dataset_id_agency_id",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(op.f("ix_agency_dataset_id"), "agency", ["dataset_id"], unique=False)
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("dataset_id", sa.BigInteger(), nullable=True),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("dataset_name_snapshot", sa.String(length=255), nullable=True),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=True),
        sa.Column("entity_id", sa.BigInteger(), nullable=True),
        sa.Column("entity_gtfs_id", sa.Text(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("before_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("request_id", sa.String(length=32), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('CREATE', 'UPDATE', 'DELETE', 'IMPORT', 'EXPORT', 'COPY_TRIP', 'TIME_SHIFT', 'GENERATE_SHAPE', 'APPLY_DIFF', 'LOGIN', 'PERMISSION_CHANGE')",
            name=op.f("ck_audit_logs_action_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_audit_logs_dataset_id"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_audit_logs_project_id"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_audit_logs_user_id"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"], unique=False)
    op.create_index(
        "ix_audit_logs_dataset_id_created_at",
        "audit_logs",
        ["dataset_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_audit_logs_entity_type_entity_id",
        "audit_logs",
        ["entity_type", "entity_id"],
        unique=False,
    )
    op.create_index(
        "ix_audit_logs_user_id_created_at", "audit_logs", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "dataset_files",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("present", sa.Boolean(), nullable=False),
        sa.Column("recognized", sa.Boolean(), nullable=False),
        sa.Column("header_columns", sa.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("unknown_columns", sa.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("encoding", sa.String(length=32), nullable=True),
        sa.Column("newline", sa.String(length=8), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            "newline IS NULL OR newline IN ('LF', 'CRLF')",
            name=op.f("ck_dataset_files_newline_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_dataset_files_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_files")),
        sa.UniqueConstraint("dataset_id", "filename", name="uq_dataset_files_dataset_id_filename"),
    )
    op.create_table(
        "feed_info",
        sa.Column("feed_publisher_name", sa.Text(), nullable=False),
        sa.Column("feed_publisher_url", sa.Text(), nullable=False),
        sa.Column("feed_lang", sa.Text(), nullable=False),
        sa.Column("default_lang", sa.Text(), nullable=True),
        sa.Column("feed_start_date", sa.Date(), nullable=True),
        sa.Column("feed_end_date", sa.Date(), nullable=True),
        sa.Column("feed_version", sa.Text(), nullable=True),
        sa.Column("feed_contact_email", sa.Text(), nullable=True),
        sa.Column("feed_contact_url", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_feed_info_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_feed_info_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_feed_info_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_feed_info")),
    )
    op.create_index(op.f("ix_feed_info_dataset_id"), "feed_info", ["dataset_id"], unique=False)
    op.create_table(
        "jobs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'queued'"), nullable=False
        ),
        sa.Column("dataset_id", sa.BigInteger(), nullable=True),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "params", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("progress", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("step", sa.Text(), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("celery_task_id", sa.String(length=64), nullable=True),
        sa.Column(
            "cancel_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "queued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'canceled')",
            name=op.f("ck_jobs_status_valid"),
        ),
        sa.CheckConstraint(
            "type IN ('IMPORT_ZIP', 'IMPORT_URL', 'IMPORT_REPOSITORY', 'EXPORT', 'VALIDATE', 'APPLY_DIFF', 'DATASET_DUPLICATE', 'DATASET_DELETE', 'RECALC_SHAPE_GEOM', 'CASCADE_DELETE', 'RT_POLL', 'RT_REMATCH', 'RT_PURGE')",
            name=op.f("ck_jobs_type_valid"),
        ),
        sa.CheckConstraint("progress BETWEEN 0 AND 100", name=op.f("ck_jobs_progress_range")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_jobs_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_jobs_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name=op.f("fk_jobs_project_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
    )
    op.create_index(
        "ix_jobs_dataset_id_queued_at", "jobs", ["dataset_id", "queued_at"], unique=False
    )
    op.create_index(
        "ix_jobs_status_active",
        "jobs",
        ["status"],
        unique=False,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_table(
        "jp_offices",
        sa.Column("office_id", sa.Text(), nullable=False),
        sa.Column("office_name", sa.Text(), nullable=True),
        sa.Column("office_url", sa.Text(), nullable=True),
        sa.Column("office_phone", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_jp_offices_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_jp_offices_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_jp_offices_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_jp_offices")),
        sa.UniqueConstraint("dataset_id", "office_id", name="uq_jp_offices_dataset_id_office_id"),
    )
    op.create_index(op.f("ix_jp_offices_dataset_id"), "jp_offices", ["dataset_id"], unique=False)
    op.create_table(
        "jp_patterns",
        sa.Column("jp_pattern_id", sa.Text(), nullable=False),
        sa.Column("route_update_date", sa.Date(), nullable=True),
        sa.Column("origin_stop", sa.Text(), nullable=True),
        sa.Column("via_stop", sa.Text(), nullable=True),
        sa.Column("destination_stop", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_jp_patterns_created_by"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_jp_patterns_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_jp_patterns_updated_by"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_jp_patterns")),
        sa.UniqueConstraint(
            "dataset_id", "jp_pattern_id", name="uq_jp_patterns_dataset_id_jp_pattern_id"
        ),
    )
    op.create_index(op.f("ix_jp_patterns_dataset_id"), "jp_patterns", ["dataset_id"], unique=False)
    op.create_table(
        "levels",
        sa.Column("level_id", sa.Text(), nullable=False),
        sa.Column("level_index", sa.Double(), nullable=False),
        sa.Column("level_name", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_levels_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_levels_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_levels_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_levels")),
        sa.UniqueConstraint("dataset_id", "level_id", name="uq_levels_dataset_id_level_id"),
    )
    op.create_index(op.f("ix_levels_dataset_id"), "levels", ["dataset_id"], unique=False)
    op.create_table(
        "services",
        sa.Column("service_id", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "source IN ('calendar', 'calendar_dates', 'both')",
            name=op.f("ck_services_source_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_services_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_services_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_services_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_services")),
        sa.UniqueConstraint("dataset_id", "service_id", name="uq_services_dataset_id_service_id"),
    )
    op.create_index(op.f("ix_services_dataset_id"), "services", ["dataset_id"], unique=False)
    op.create_table(
        "shapes",
        sa.Column("shape_id", sa.Text(), nullable=False),
        sa.Column(
            "geom",
            Geometry(
                geometry_type="LINESTRING",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column(
            "geom_simplified",
            Geometry(
                geometry_type="LINESTRING",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column("geom_stale", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("point_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_distance_m", sa.Double(), nullable=True),
        sa.Column("dist_unit", sa.String(length=8), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "dist_unit IS NULL OR dist_unit IN ('m', 'km', 'mi', 'ft', 'unknown')",
            name=op.f("ck_shapes_dist_unit_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_shapes_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_shapes_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_shapes_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_shapes")),
        sa.UniqueConstraint("dataset_id", "shape_id", name="uq_shapes_dataset_id_shape_id"),
    )
    op.create_index(op.f("ix_shapes_dataset_id"), "shapes", ["dataset_id"], unique=False)
    op.create_index("ix_shapes_geom", "shapes", ["geom"], unique=False, postgresql_using="gist")
    op.create_table(
        "translations",
        sa.Column("table_name", sa.String(length=64), nullable=False),
        sa.Column("field_name", sa.String(length=64), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("translation", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Text(), nullable=True),
        sa.Column("record_sub_id", sa.Text(), nullable=True),
        sa.Column("field_value", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "(record_id IS NOT NULL) <> (field_value IS NOT NULL)",
            name=op.f("ck_translations_record_id_xor_field_value"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_translations_created_by"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_translations_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_translations_updated_by"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_translations")),
        sa.UniqueConstraint(
            "dataset_id",
            "table_name",
            "field_name",
            "language",
            "record_id",
            "record_sub_id",
            "field_value",
            name="uq_translations_target",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        op.f("ix_translations_dataset_id"), "translations", ["dataset_id"], unique=False
    )
    op.create_index(
        "ix_translations_record_lookup",
        "translations",
        ["dataset_id", "table_name", "record_id", "field_name", "language"],
        unique=False,
    )
    op.create_index(
        "ix_translations_value_lookup",
        "translations",
        ["dataset_id", "table_name", "field_name", "language", "field_value"],
        unique=False,
    )
    op.create_table(
        "calendar",
        sa.Column("service_pk", sa.BigInteger(), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("monday", sa.SmallInteger(), nullable=False),
        sa.Column("tuesday", sa.SmallInteger(), nullable=False),
        sa.Column("wednesday", sa.SmallInteger(), nullable=False),
        sa.Column("thursday", sa.SmallInteger(), nullable=False),
        sa.Column("friday", sa.SmallInteger(), nullable=False),
        sa.Column("saturday", sa.SmallInteger(), nullable=False),
        sa.Column("sunday", sa.SmallInteger(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint("end_date >= start_date", name=op.f("ck_calendar_period_ordered")),
        sa.CheckConstraint("friday IN (0, 1)", name=op.f("ck_calendar_friday_valid")),
        sa.CheckConstraint("monday IN (0, 1)", name=op.f("ck_calendar_monday_valid")),
        sa.CheckConstraint("saturday IN (0, 1)", name=op.f("ck_calendar_saturday_valid")),
        sa.CheckConstraint("sunday IN (0, 1)", name=op.f("ck_calendar_sunday_valid")),
        sa.CheckConstraint("thursday IN (0, 1)", name=op.f("ck_calendar_thursday_valid")),
        sa.CheckConstraint("tuesday IN (0, 1)", name=op.f("ck_calendar_tuesday_valid")),
        sa.CheckConstraint("wednesday IN (0, 1)", name=op.f("ck_calendar_wednesday_valid")),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_calendar_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["service_pk"], ["services.pk"], name=op.f("fk_calendar_service_pk"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("service_pk", name=op.f("pk_calendar")),
    )
    op.create_index(op.f("ix_calendar_dataset_id"), "calendar", ["dataset_id"], unique=False)
    op.create_table(
        "calendar_dates",
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("service_pk", sa.BigInteger(), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("exception_type", sa.SmallInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint(
            "exception_type IN (1, 2)", name=op.f("ck_calendar_dates_exception_type_valid")
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_calendar_dates_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["service_pk"],
            ["services.pk"],
            name=op.f("fk_calendar_dates_service_pk"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_calendar_dates")),
        sa.UniqueConstraint("service_pk", "date", name="uq_calendar_dates_service_pk_date"),
    )
    op.create_index(
        "ix_calendar_dates_dataset_id_date", "calendar_dates", ["dataset_id", "date"], unique=False
    )
    op.create_table(
        "fare_attributes",
        sa.Column("fare_id", sa.Text(), nullable=False),
        sa.Column("price", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("currency_type", sa.String(length=3), nullable=False),
        sa.Column("payment_method", sa.SmallInteger(), nullable=False),
        sa.Column("transfers", sa.SmallInteger(), nullable=True),
        sa.Column("agency_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_agency_id", sa.Text(), nullable=True),
        sa.Column("transfer_duration", sa.Integer(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "payment_method IN (0, 1)", name=op.f("ck_fare_attributes_payment_method_valid")
        ),
        sa.CheckConstraint("price >= 0", name=op.f("ck_fare_attributes_price_non_negative")),
        sa.CheckConstraint(
            "transfers IS NULL OR transfers BETWEEN 0 AND 2",
            name=op.f("ck_fare_attributes_transfers_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_pk"],
            ["agency.pk"],
            name=op.f("fk_fare_attributes_agency_pk"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_fare_attributes_created_by"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_fare_attributes_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_fare_attributes_updated_by"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_fare_attributes")),
        sa.UniqueConstraint("dataset_id", "fare_id", name="uq_fare_attributes_dataset_id_fare_id"),
    )
    op.create_index(
        op.f("ix_fare_attributes_dataset_id"), "fare_attributes", ["dataset_id"], unique=False
    )
    op.create_table(
        "jp_agency_info",
        sa.Column("agency_pk", sa.BigInteger(), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("agency_official_name", sa.Text(), nullable=True),
        sa.Column("agency_zip_number", sa.Text(), nullable=True),
        sa.Column("agency_address", sa.Text(), nullable=True),
        sa.Column("agency_president_pos", sa.Text(), nullable=True),
        sa.Column("agency_president_name", sa.Text(), nullable=True),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.ForeignKeyConstraint(
            ["agency_pk"],
            ["agency.pk"],
            name=op.f("fk_jp_agency_info_agency_pk"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_jp_agency_info_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("agency_pk", name=op.f("pk_jp_agency_info")),
    )
    op.create_index(
        op.f("ix_jp_agency_info_dataset_id"), "jp_agency_info", ["dataset_id"], unique=False
    )
    op.create_table(
        "routes",
        sa.Column("route_id", sa.Text(), nullable=False),
        sa.Column("agency_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_agency_id", sa.Text(), nullable=True),
        sa.Column("route_short_name", sa.Text(), nullable=True),
        sa.Column("route_long_name", sa.Text(), nullable=True),
        sa.Column("route_desc", sa.Text(), nullable=True),
        sa.Column("route_type", sa.Integer(), nullable=False),
        sa.Column("route_url", sa.Text(), nullable=True),
        sa.Column("route_color", sa.String(length=6), nullable=True),
        sa.Column("route_text_color", sa.String(length=6), nullable=True),
        sa.Column("route_sort_order", sa.Integer(), nullable=True),
        sa.Column("continuous_pickup", sa.SmallInteger(), nullable=True),
        sa.Column("continuous_drop_off", sa.SmallInteger(), nullable=True),
        sa.Column("network_id", sa.Text(), nullable=True),
        sa.Column("cemv_support", sa.SmallInteger(), nullable=True),
        sa.Column("jp_parent_route_id", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "route_color IS NULL OR route_color ~ '^[0-9A-Fa-f]{6}$'",
            name=op.f("ck_routes_route_color_hex"),
        ),
        sa.CheckConstraint(
            "route_text_color IS NULL OR route_text_color ~ '^[0-9A-Fa-f]{6}$'",
            name=op.f("ck_routes_route_text_color_hex"),
        ),
        sa.CheckConstraint(
            "continuous_drop_off IS NULL OR continuous_drop_off BETWEEN 0 AND 3",
            name=op.f("ck_routes_continuous_drop_off_valid"),
        ),
        sa.CheckConstraint(
            "continuous_pickup IS NULL OR continuous_pickup BETWEEN 0 AND 3",
            name=op.f("ck_routes_continuous_pickup_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_pk"], ["agency.pk"], name=op.f("fk_routes_agency_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_routes_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_routes_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_routes_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_routes")),
        sa.UniqueConstraint("dataset_id", "route_id", name="uq_routes_dataset_id_route_id"),
    )
    op.create_index("ix_routes_agency_pk", "routes", ["agency_pk"], unique=False)
    op.create_index(op.f("ix_routes_dataset_id"), "routes", ["dataset_id"], unique=False)
    op.create_index(
        "ix_routes_dataset_id_jp_parent_route_id",
        "routes",
        ["dataset_id", "jp_parent_route_id"],
        unique=False,
        postgresql_where=sa.text("jp_parent_route_id IS NOT NULL"),
    )
    op.create_index(
        "ix_routes_dataset_id_route_sort_order",
        "routes",
        ["dataset_id", sa.literal_column("route_sort_order NULLS LAST"), "route_short_name"],
        unique=False,
    )
    op.create_table(
        "shape_points",
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("shape_pk", sa.BigInteger(), nullable=False),
        sa.Column("shape_pt_sequence", sa.Integer(), nullable=False),
        sa.Column("shape_pt_lat", sa.Double(), nullable=False),
        sa.Column("shape_pt_lon", sa.Double(), nullable=False),
        sa.Column("shape_dist_traveled", sa.Double(), nullable=True),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint(
            "shape_dist_traveled IS NULL OR shape_dist_traveled >= 0",
            name=op.f("ck_shape_points_dist_non_negative"),
        ),
        sa.CheckConstraint(
            "shape_pt_lat BETWEEN -90 AND 90", name=op.f("ck_shape_points_lat_range")
        ),
        sa.CheckConstraint(
            "shape_pt_lon BETWEEN -180 AND 180", name=op.f("ck_shape_points_lon_range")
        ),
        sa.CheckConstraint(
            "shape_pt_sequence >= 0", name=op.f("ck_shape_points_sequence_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["shape_pk"], ["shapes.pk"], name=op.f("fk_shape_points_shape_pk"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_shape_points")),
        sa.UniqueConstraint(
            "shape_pk", "shape_pt_sequence", name="uq_shape_points_shape_pk_shape_pt_sequence"
        ),
    )
    op.create_table(
        "stops",
        sa.Column("stop_id", sa.Text(), nullable=False),
        sa.Column("stop_code", sa.Text(), nullable=True),
        sa.Column("stop_name", sa.Text(), nullable=True),
        sa.Column("tts_stop_name", sa.Text(), nullable=True),
        sa.Column("stop_desc", sa.Text(), nullable=True),
        sa.Column("stop_lat", sa.Double(), nullable=True),
        sa.Column("stop_lon", sa.Double(), nullable=True),
        sa.Column(
            "geom",
            Geometry(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            sa.Computed("ST_SetSRID(ST_MakePoint(stop_lon, stop_lat), 4326)", persisted=True),
            nullable=True,
        ),
        sa.Column("zone_id", sa.Text(), nullable=True),
        sa.Column("stop_url", sa.Text(), nullable=True),
        sa.Column("location_type", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("parent_station_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_parent_station", sa.Text(), nullable=True),
        sa.Column("stop_timezone", sa.Text(), nullable=True),
        sa.Column("wheelchair_boarding", sa.SmallInteger(), nullable=True),
        sa.Column("level_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_level_id", sa.Text(), nullable=True),
        sa.Column("platform_code", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "location_type BETWEEN 0 AND 4", name=op.f("ck_stops_location_type_valid")
        ),
        sa.CheckConstraint(
            "stop_lat IS NULL OR stop_lat BETWEEN -90 AND 90", name=op.f("ck_stops_lat_range")
        ),
        sa.CheckConstraint(
            "stop_lon IS NULL OR stop_lon BETWEEN -180 AND 180", name=op.f("ck_stops_lon_range")
        ),
        sa.CheckConstraint(
            "wheelchair_boarding IS NULL OR wheelchair_boarding BETWEEN 0 AND 2",
            name=op.f("ck_stops_wheelchair_boarding_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_stops_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_stops_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["level_pk"], ["levels.pk"], name=op.f("fk_stops_level_pk"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["parent_station_pk"],
            ["stops.pk"],
            name=op.f("fk_stops_parent_station_pk"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_stops_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_stops")),
        sa.UniqueConstraint("dataset_id", "stop_id", name="uq_stops_dataset_id_stop_id"),
    )
    op.create_index(op.f("ix_stops_dataset_id"), "stops", ["dataset_id"], unique=False)
    op.create_index(
        "ix_stops_dataset_id_stop_name", "stops", ["dataset_id", "stop_name"], unique=False
    )
    op.create_index("ix_stops_geom", "stops", ["geom"], unique=False, postgresql_using="gist")
    op.create_index(
        "ix_stops_parent_station_pk",
        "stops",
        ["parent_station_pk"],
        unique=False,
        postgresql_where=sa.text("parent_station_pk IS NOT NULL"),
    )
    op.create_index(
        "ix_stops_stop_name_trgm",
        "stops",
        ["stop_name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"stop_name": "gin_trgm_ops"},
    )
    op.create_table(
        "validation_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("trigger", sa.String(length=20), nullable=False),
        sa.Column("profile", sa.String(length=20), nullable=False),
        sa.Column("validator_version", sa.String(length=32), nullable=False),
        sa.Column("external_validator", sa.String(length=64), nullable=True),
        sa.Column("job_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("warning_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("info_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "truncated_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "trigger IN ('import', 'manual', 'pre_export', 'pre_diff_apply')",
            name=op.f("ck_validation_runs_trigger_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_validation_runs_created_by"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_validation_runs_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_validation_runs_job_id"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_validation_runs")),
    )
    op.create_index(
        "ix_validation_runs_dataset_id_started_at",
        "validation_runs",
        ["dataset_id", "started_at"],
        unique=False,
    )
    op.create_table(
        "fare_rules",
        sa.Column("fare_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_fare_id", sa.Text(), nullable=True),
        sa.Column("route_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_route_id", sa.Text(), nullable=True),
        sa.Column("origin_id", sa.Text(), nullable=True),
        sa.Column("destination_id", sa.Text(), nullable=True),
        sa.Column("contains_id", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_fare_rules_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_fare_rules_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fare_pk"],
            ["fare_attributes.pk"],
            name=op.f("fk_fare_rules_fare_pk"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["route_pk"], ["routes.pk"], name=op.f("fk_fare_rules_route_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_fare_rules_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_fare_rules")),
    )
    op.create_index(op.f("ix_fare_rules_dataset_id"), "fare_rules", ["dataset_id"], unique=False)
    op.create_index("ix_fare_rules_fare_pk", "fare_rules", ["fare_pk"], unique=False)
    op.create_index("ix_fare_rules_route_pk", "fare_rules", ["route_pk"], unique=False)
    op.create_table(
        "jp_route_info",
        sa.Column("route_pk", sa.BigInteger(), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("route_update_date", sa.Date(), nullable=True),
        sa.Column("origin_stop", sa.Text(), nullable=True),
        sa.Column("via_stop", sa.Text(), nullable=True),
        sa.Column("destination_stop", sa.Text(), nullable=True),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_jp_route_info_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["route_pk"], ["routes.pk"], name=op.f("fk_jp_route_info_route_pk"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("route_pk", name=op.f("pk_jp_route_info")),
    )
    op.create_index(
        op.f("ix_jp_route_info_dataset_id"), "jp_route_info", ["dataset_id"], unique=False
    )
    op.create_table(
        "pathways",
        sa.Column("pathway_id", sa.Text(), nullable=False),
        sa.Column("from_stop_pk", sa.BigInteger(), nullable=True),
        sa.Column("to_stop_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_from_stop_id", sa.Text(), nullable=True),
        sa.Column("raw_to_stop_id", sa.Text(), nullable=True),
        sa.Column("pathway_mode", sa.SmallInteger(), nullable=False),
        sa.Column("is_bidirectional", sa.SmallInteger(), nullable=False),
        sa.Column("length", sa.Double(), nullable=True),
        sa.Column("traversal_time", sa.Integer(), nullable=True),
        sa.Column("stair_count", sa.Integer(), nullable=True),
        sa.Column("max_slope", sa.Double(), nullable=True),
        sa.Column("min_width", sa.Double(), nullable=True),
        sa.Column("signposted_as", sa.Text(), nullable=True),
        sa.Column("reversed_signposted_as", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "is_bidirectional IN (0, 1)", name=op.f("ck_pathways_is_bidirectional_valid")
        ),
        sa.CheckConstraint(
            "length IS NULL OR length >= 0", name=op.f("ck_pathways_length_non_negative")
        ),
        sa.CheckConstraint(
            "pathway_mode BETWEEN 1 AND 7", name=op.f("ck_pathways_pathway_mode_valid")
        ),
        sa.CheckConstraint(
            "traversal_time IS NULL OR traversal_time >= 0",
            name=op.f("ck_pathways_traversal_time_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_pathways_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_pathways_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["from_stop_pk"],
            ["stops.pk"],
            name=op.f("fk_pathways_from_stop_pk"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["to_stop_pk"], ["stops.pk"], name=op.f("fk_pathways_to_stop_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_pathways_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_pathways")),
        sa.UniqueConstraint("dataset_id", "pathway_id", name="uq_pathways_dataset_id_pathway_id"),
    )
    op.create_index(op.f("ix_pathways_dataset_id"), "pathways", ["dataset_id"], unique=False)
    op.create_index("ix_pathways_from_stop_pk", "pathways", ["from_stop_pk"], unique=False)
    op.create_index("ix_pathways_to_stop_pk", "pathways", ["to_stop_pk"], unique=False)
    op.create_table(
        "trips",
        sa.Column("trip_id", sa.Text(), nullable=False),
        sa.Column("route_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_route_id", sa.Text(), nullable=True),
        sa.Column("service_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_service_id", sa.Text(), nullable=True),
        sa.Column("shape_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_shape_id", sa.Text(), nullable=True),
        sa.Column("trip_headsign", sa.Text(), nullable=True),
        sa.Column("trip_short_name", sa.Text(), nullable=True),
        sa.Column("direction_id", sa.SmallInteger(), nullable=True),
        sa.Column("block_id", sa.Text(), nullable=True),
        sa.Column("wheelchair_accessible", sa.SmallInteger(), nullable=True),
        sa.Column("bikes_allowed", sa.SmallInteger(), nullable=True),
        sa.Column("cars_allowed", sa.SmallInteger(), nullable=True),
        sa.Column("jp_pattern_id", sa.Text(), nullable=True),
        sa.Column("jp_pattern_pk", sa.BigInteger(), nullable=True),
        sa.Column("jp_trip_desc", sa.Text(), nullable=True),
        sa.Column("jp_trip_desc_symbol", sa.Text(), nullable=True),
        sa.Column("jp_office_id", sa.Text(), nullable=True),
        sa.Column("jp_office_pk", sa.BigInteger(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "bikes_allowed IS NULL OR bikes_allowed BETWEEN 0 AND 2",
            name=op.f("ck_trips_bikes_allowed_valid"),
        ),
        sa.CheckConstraint(
            "cars_allowed IS NULL OR cars_allowed BETWEEN 0 AND 2",
            name=op.f("ck_trips_cars_allowed_valid"),
        ),
        sa.CheckConstraint(
            "direction_id IS NULL OR direction_id IN (0, 1)",
            name=op.f("ck_trips_direction_id_valid"),
        ),
        sa.CheckConstraint(
            "wheelchair_accessible IS NULL OR wheelchair_accessible BETWEEN 0 AND 2",
            name=op.f("ck_trips_wheelchair_accessible_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_trips_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_trips_dataset_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["jp_office_pk"],
            ["jp_offices.pk"],
            name=op.f("fk_trips_jp_office_pk"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["jp_pattern_pk"],
            ["jp_patterns.pk"],
            name=op.f("fk_trips_jp_pattern_pk"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["route_pk"], ["routes.pk"], name=op.f("fk_trips_route_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["service_pk"], ["services.pk"], name=op.f("fk_trips_service_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["shape_pk"], ["shapes.pk"], name=op.f("fk_trips_shape_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_trips_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_trips")),
        sa.UniqueConstraint("dataset_id", "trip_id", name="uq_trips_dataset_id_trip_id"),
    )
    op.create_index(op.f("ix_trips_dataset_id"), "trips", ["dataset_id"], unique=False)
    op.create_index(
        "ix_trips_dataset_id_block_id",
        "trips",
        ["dataset_id", "block_id"],
        unique=False,
        postgresql_where=sa.text("block_id IS NOT NULL"),
    )
    op.create_index(
        "ix_trips_dataset_id_jp_pattern_id",
        "trips",
        ["dataset_id", "jp_pattern_id"],
        unique=False,
        postgresql_where=sa.text("jp_pattern_id IS NOT NULL"),
    )
    op.create_index("ix_trips_route_pk", "trips", ["route_pk"], unique=False)
    op.create_index(
        "ix_trips_route_pk_direction_id", "trips", ["route_pk", "direction_id"], unique=False
    )
    op.create_index("ix_trips_service_pk", "trips", ["service_pk"], unique=False)
    op.create_index(
        "ix_trips_shape_pk",
        "trips",
        ["shape_pk"],
        unique=False,
        postgresql_where=sa.text("shape_pk IS NOT NULL"),
    )
    op.create_table(
        "validation_issues",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("severity", sa.String(length=8), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("entity_table", sa.String(length=64), nullable=True),
        sa.Column("entity_pk", sa.BigInteger(), nullable=True),
        sa.Column("entity_gtfs_id", sa.Text(), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=True),
        sa.Column("line_number", sa.Integer(), nullable=True),
        sa.Column("column_name", sa.String(length=64), nullable=True),
        sa.Column(
            "context", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.CheckConstraint(
            "severity IN ('ERROR', 'WARNING', 'INFO')",
            name=op.f("ck_validation_issues_severity_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_validation_issues_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["validation_runs.id"],
            name=op.f("fk_validation_issues_run_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_validation_issues")),
    )
    op.create_index(
        "ix_validation_issues_entity",
        "validation_issues",
        ["dataset_id", "entity_table", "entity_pk"],
        unique=False,
        postgresql_where=sa.text("entity_pk IS NOT NULL"),
    )
    op.create_index(
        "ix_validation_issues_run_id_code", "validation_issues", ["run_id", "code"], unique=False
    )
    op.create_index(
        "ix_validation_issues_run_id_severity",
        "validation_issues",
        ["run_id", "severity"],
        unique=False,
    )
    op.create_table(
        "attributions",
        sa.Column("attribution_id", sa.Text(), nullable=True),
        sa.Column("agency_pk", sa.BigInteger(), nullable=True),
        sa.Column("route_pk", sa.BigInteger(), nullable=True),
        sa.Column("trip_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_agency_id", sa.Text(), nullable=True),
        sa.Column("raw_route_id", sa.Text(), nullable=True),
        sa.Column("raw_trip_id", sa.Text(), nullable=True),
        sa.Column("organization_name", sa.Text(), nullable=False),
        sa.Column("is_producer", sa.SmallInteger(), nullable=True),
        sa.Column("is_operator", sa.SmallInteger(), nullable=True),
        sa.Column("is_authority", sa.SmallInteger(), nullable=True),
        sa.Column("attribution_url", sa.Text(), nullable=True),
        sa.Column("attribution_email", sa.Text(), nullable=True),
        sa.Column("attribution_phone", sa.Text(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "coalesce(is_producer, 0) = 1 OR coalesce(is_operator, 0) = 1 OR coalesce(is_authority, 0) = 1",
            name=op.f("ck_attributions_at_least_one_role"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_pk"],
            ["agency.pk"],
            name=op.f("fk_attributions_agency_pk"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_attributions_created_by"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_attributions_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["route_pk"], ["routes.pk"], name=op.f("fk_attributions_route_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["trip_pk"], ["trips.pk"], name=op.f("fk_attributions_trip_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_attributions_updated_by"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_attributions")),
        sa.UniqueConstraint(
            "dataset_id",
            "attribution_id",
            name="uq_attributions_dataset_id_attribution_id",
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ix_attributions_dataset_id"), "attributions", ["dataset_id"], unique=False
    )
    op.create_table(
        "frequencies",
        sa.Column("trip_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_trip_id", sa.Text(), nullable=True),
        sa.Column("start_time", sa.Integer(), nullable=False),
        sa.Column("end_time", sa.Integer(), nullable=False),
        sa.Column("headway_secs", sa.Integer(), nullable=False),
        sa.Column("exact_times", sa.SmallInteger(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("end_time >= start_time", name=op.f("ck_frequencies_period_ordered")),
        sa.CheckConstraint(
            "exact_times IS NULL OR exact_times IN (0, 1)",
            name=op.f("ck_frequencies_exact_times_valid"),
        ),
        sa.CheckConstraint("headway_secs > 0", name=op.f("ck_frequencies_headway_positive")),
        sa.CheckConstraint("start_time >= 0", name=op.f("ck_frequencies_start_time_non_negative")),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_frequencies_created_by"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_frequencies_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["trip_pk"], ["trips.pk"], name=op.f("fk_frequencies_trip_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_frequencies_updated_by"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_frequencies")),
        sa.UniqueConstraint("trip_pk", "start_time", name="uq_frequencies_trip_pk_start_time"),
    )
    op.create_index(op.f("ix_frequencies_dataset_id"), "frequencies", ["dataset_id"], unique=False)
    op.create_index("ix_frequencies_trip_pk", "frequencies", ["trip_pk"], unique=False)
    op.create_table(
        "stop_times",
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("trip_pk", sa.BigInteger(), nullable=False),
        sa.Column("stop_sequence", sa.Integer(), nullable=False),
        sa.Column("stop_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_stop_id", sa.Text(), nullable=True),
        sa.Column("arrival_time", sa.Integer(), nullable=True),
        sa.Column("departure_time", sa.Integer(), nullable=True),
        sa.Column("stop_headsign", sa.Text(), nullable=True),
        sa.Column("pickup_type", sa.SmallInteger(), nullable=True),
        sa.Column("drop_off_type", sa.SmallInteger(), nullable=True),
        sa.Column("continuous_pickup", sa.SmallInteger(), nullable=True),
        sa.Column("continuous_drop_off", sa.SmallInteger(), nullable=True),
        sa.Column("shape_dist_traveled", sa.Double(), nullable=True),
        sa.Column("timepoint", sa.SmallInteger(), nullable=True),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint(
            "arrival_time IS NULL OR arrival_time >= 0",
            name=op.f("ck_stop_times_arrival_non_negative"),
        ),
        sa.CheckConstraint(
            "departure_time IS NULL OR departure_time >= 0",
            name=op.f("ck_stop_times_departure_non_negative"),
        ),
        sa.CheckConstraint(
            "drop_off_type IS NULL OR drop_off_type BETWEEN 0 AND 3",
            name=op.f("ck_stop_times_drop_off_type_valid"),
        ),
        sa.CheckConstraint(
            "pickup_type IS NULL OR pickup_type BETWEEN 0 AND 3",
            name=op.f("ck_stop_times_pickup_type_valid"),
        ),
        sa.CheckConstraint(
            "shape_dist_traveled IS NULL OR shape_dist_traveled >= 0",
            name=op.f("ck_stop_times_dist_non_negative"),
        ),
        sa.CheckConstraint("stop_sequence >= 0", name=op.f("ck_stop_times_sequence_non_negative")),
        sa.CheckConstraint(
            "timepoint IS NULL OR timepoint IN (0, 1)", name=op.f("ck_stop_times_timepoint_valid")
        ),
        sa.ForeignKeyConstraint(
            ["stop_pk"], ["stops.pk"], name=op.f("fk_stop_times_stop_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["trip_pk"], ["trips.pk"], name=op.f("fk_stop_times_trip_pk"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_stop_times")),
        sa.UniqueConstraint("trip_pk", "stop_sequence", name="uq_stop_times_trip_pk_stop_sequence"),
    )
    op.create_index("ix_stop_times_stop_pk", "stop_times", ["stop_pk"], unique=False)
    op.create_table(
        "transfers",
        sa.Column("from_stop_pk", sa.BigInteger(), nullable=True),
        sa.Column("to_stop_pk", sa.BigInteger(), nullable=True),
        sa.Column("from_route_pk", sa.BigInteger(), nullable=True),
        sa.Column("to_route_pk", sa.BigInteger(), nullable=True),
        sa.Column("from_trip_pk", sa.BigInteger(), nullable=True),
        sa.Column("to_trip_pk", sa.BigInteger(), nullable=True),
        sa.Column("raw_from_stop_id", sa.Text(), nullable=True),
        sa.Column("raw_to_stop_id", sa.Text(), nullable=True),
        sa.Column("raw_from_route_id", sa.Text(), nullable=True),
        sa.Column("raw_to_route_id", sa.Text(), nullable=True),
        sa.Column("raw_from_trip_id", sa.Text(), nullable=True),
        sa.Column("raw_to_trip_id", sa.Text(), nullable=True),
        sa.Column("transfer_type", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("min_transfer_time", sa.Integer(), nullable=True),
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "extra_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "min_transfer_time IS NULL OR min_transfer_time >= 0",
            name=op.f("ck_transfers_min_transfer_time_valid"),
        ),
        sa.CheckConstraint(
            "transfer_type BETWEEN 0 AND 5", name=op.f("ck_transfers_transfer_type_valid")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_transfers_created_by"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_transfers_dataset_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["from_route_pk"],
            ["routes.pk"],
            name=op.f("fk_transfers_from_route_pk"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["from_stop_pk"],
            ["stops.pk"],
            name=op.f("fk_transfers_from_stop_pk"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["from_trip_pk"],
            ["trips.pk"],
            name=op.f("fk_transfers_from_trip_pk"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["to_route_pk"],
            ["routes.pk"],
            name=op.f("fk_transfers_to_route_pk"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["to_stop_pk"], ["stops.pk"], name=op.f("fk_transfers_to_stop_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["to_trip_pk"], ["trips.pk"], name=op.f("fk_transfers_to_trip_pk"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_transfers_updated_by"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_transfers")),
    )
    op.create_index(op.f("ix_transfers_dataset_id"), "transfers", ["dataset_id"], unique=False)
    op.create_index("ix_transfers_from_stop_pk", "transfers", ["from_stop_pk"], unique=False)
    op.create_index("ix_transfers_to_stop_pk", "transfers", ["to_stop_pk"], unique=False)
    # ### end Alembic commands ###

    # --- 循環 FK は手で追加する -------------------------------------------------
    # datasets.latest_validation_run_id → validation_runs.id と
    # validation_runs.dataset_id → datasets.id が相互参照になるため、
    # どちらかを CREATE TABLE の後に ALTER で足す必要がある。
    # モデル側は `use_alter=True` を指定しているが、autogenerate は
    # この FK を CREATE TABLE にもインラインで出さず、ALTER としても
    # 出さない（`alembic check` が差分として検出する）。ここで補う。
    op.create_foreign_key(
        "fk_datasets_latest_validation_run_id",
        "datasets",
        "validation_runs",
        ["latest_validation_run_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    # 循環 FK を先に落とす。残っていると datasets / validation_runs の
    # どちらを先に drop しても失敗する。
    op.drop_constraint(
        "fk_datasets_latest_validation_run_id", "datasets", type_="foreignkey"
    )

    # autogenerate で生成し、内容を確認済み。
    op.drop_index("ix_transfers_to_stop_pk", table_name="transfers")
    op.drop_index("ix_transfers_from_stop_pk", table_name="transfers")
    op.drop_index(op.f("ix_transfers_dataset_id"), table_name="transfers")
    op.drop_table("transfers")
    op.drop_index("ix_stop_times_stop_pk", table_name="stop_times")
    op.drop_table("stop_times")
    op.drop_index("ix_frequencies_trip_pk", table_name="frequencies")
    op.drop_index(op.f("ix_frequencies_dataset_id"), table_name="frequencies")
    op.drop_table("frequencies")
    op.drop_index(op.f("ix_attributions_dataset_id"), table_name="attributions")
    op.drop_table("attributions")
    op.drop_index("ix_validation_issues_run_id_severity", table_name="validation_issues")
    op.drop_index("ix_validation_issues_run_id_code", table_name="validation_issues")
    op.drop_index(
        "ix_validation_issues_entity",
        table_name="validation_issues",
        postgresql_where=sa.text("entity_pk IS NOT NULL"),
    )
    op.drop_table("validation_issues")
    op.drop_index(
        "ix_trips_shape_pk", table_name="trips", postgresql_where=sa.text("shape_pk IS NOT NULL")
    )
    op.drop_index("ix_trips_service_pk", table_name="trips")
    op.drop_index("ix_trips_route_pk_direction_id", table_name="trips")
    op.drop_index("ix_trips_route_pk", table_name="trips")
    op.drop_index(
        "ix_trips_dataset_id_jp_pattern_id",
        table_name="trips",
        postgresql_where=sa.text("jp_pattern_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_trips_dataset_id_block_id",
        table_name="trips",
        postgresql_where=sa.text("block_id IS NOT NULL"),
    )
    op.drop_index(op.f("ix_trips_dataset_id"), table_name="trips")
    op.drop_table("trips")
    op.drop_index("ix_pathways_to_stop_pk", table_name="pathways")
    op.drop_index("ix_pathways_from_stop_pk", table_name="pathways")
    op.drop_index(op.f("ix_pathways_dataset_id"), table_name="pathways")
    op.drop_table("pathways")
    op.drop_index(op.f("ix_jp_route_info_dataset_id"), table_name="jp_route_info")
    op.drop_table("jp_route_info")
    op.drop_index("ix_fare_rules_route_pk", table_name="fare_rules")
    op.drop_index("ix_fare_rules_fare_pk", table_name="fare_rules")
    op.drop_index(op.f("ix_fare_rules_dataset_id"), table_name="fare_rules")
    op.drop_table("fare_rules")
    op.drop_index("ix_validation_runs_dataset_id_started_at", table_name="validation_runs")
    op.drop_table("validation_runs")
    op.drop_index(
        "ix_stops_stop_name_trgm",
        table_name="stops",
        postgresql_using="gin",
        postgresql_ops={"stop_name": "gin_trgm_ops"},
    )
    op.drop_index(
        "ix_stops_parent_station_pk",
        table_name="stops",
        postgresql_where=sa.text("parent_station_pk IS NOT NULL"),
    )
    op.drop_index("ix_stops_geom", table_name="stops", postgresql_using="gist")
    op.drop_index("ix_stops_dataset_id_stop_name", table_name="stops")
    op.drop_index(op.f("ix_stops_dataset_id"), table_name="stops")
    op.drop_table("stops")
    op.drop_table("shape_points")
    op.drop_index("ix_routes_dataset_id_route_sort_order", table_name="routes")
    op.drop_index(
        "ix_routes_dataset_id_jp_parent_route_id",
        table_name="routes",
        postgresql_where=sa.text("jp_parent_route_id IS NOT NULL"),
    )
    op.drop_index(op.f("ix_routes_dataset_id"), table_name="routes")
    op.drop_index("ix_routes_agency_pk", table_name="routes")
    op.drop_table("routes")
    op.drop_index(op.f("ix_jp_agency_info_dataset_id"), table_name="jp_agency_info")
    op.drop_table("jp_agency_info")
    op.drop_index(op.f("ix_fare_attributes_dataset_id"), table_name="fare_attributes")
    op.drop_table("fare_attributes")
    op.drop_index("ix_calendar_dates_dataset_id_date", table_name="calendar_dates")
    op.drop_table("calendar_dates")
    op.drop_index(op.f("ix_calendar_dataset_id"), table_name="calendar")
    op.drop_table("calendar")
    op.drop_index("ix_translations_value_lookup", table_name="translations")
    op.drop_index("ix_translations_record_lookup", table_name="translations")
    op.drop_index(op.f("ix_translations_dataset_id"), table_name="translations")
    op.drop_table("translations")
    op.drop_index("ix_shapes_geom", table_name="shapes", postgresql_using="gist")
    op.drop_index(op.f("ix_shapes_dataset_id"), table_name="shapes")
    op.drop_table("shapes")
    op.drop_index(op.f("ix_services_dataset_id"), table_name="services")
    op.drop_table("services")
    op.drop_index(op.f("ix_levels_dataset_id"), table_name="levels")
    op.drop_table("levels")
    op.drop_index(op.f("ix_jp_patterns_dataset_id"), table_name="jp_patterns")
    op.drop_table("jp_patterns")
    op.drop_index(op.f("ix_jp_offices_dataset_id"), table_name="jp_offices")
    op.drop_table("jp_offices")
    op.drop_index(
        "ix_jobs_status_active",
        table_name="jobs",
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.drop_index("ix_jobs_dataset_id_queued_at", table_name="jobs")
    op.drop_table("jobs")
    op.drop_index(op.f("ix_feed_info_dataset_id"), table_name="feed_info")
    op.drop_table("feed_info")
    op.drop_table("dataset_files")
    op.drop_index("ix_audit_logs_user_id_created_at", table_name="audit_logs")
    op.drop_index("ix_audit_logs_entity_type_entity_id", table_name="audit_logs")
    op.drop_index("ix_audit_logs_dataset_id_created_at", table_name="audit_logs")
    op.drop_index("ix_audit_logs_created_at", table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_index(op.f("ix_agency_dataset_id"), table_name="agency")
    op.drop_table("agency")
    op.drop_index("ix_datasets_project_id_status", table_name="datasets")
    op.drop_table("datasets")
    op.drop_table("app_settings")
    # ### end Alembic commands ###
