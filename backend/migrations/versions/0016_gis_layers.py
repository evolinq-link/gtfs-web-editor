"""GIS分析レイヤ(Basicプラン向け / gis_features・gis_import_batches・project_gis_layers)

全国共通の参照データ(`gis_features`)と、Project ごとの表示設定
(`project_gis_layers`)を分離する。`gis_import_batches` は Shapefile
取り込みの履歴で、1 回のアップロードが 1 行になる。誤った取り込みは
batch 単位でやり直す(`gis_features.import_batch_id` の `ondelete="CASCADE"`)。

`gis_features.geom` は種別によって Point にも Polygon/MultiPolygon にも
なるため、`shapes`/`stops` と異なり汎用の `GEOMETRY` 型にする
(`app/models/gis_layer.py` 参照)。

Revision ID: 0016
Revises: 0015
Create Date: 2026-08-16

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LAYER_TYPES = (
    "population_mesh",
    "school",
    "medical_facility",
    "land_price_public",
    "land_price_prefectural",
    "elevation_slope_mesh",
    "station_ridership",
)
LAYER_TYPE_IN = "layer_type IN ('{}')".format("', '".join(LAYER_TYPES))


def upgrade() -> None:
    op.create_table(
        "gis_import_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("layer_type", sa.String(length=32), nullable=False),
        sa.Column("prefecture_code", sa.String(length=2), nullable=False),
        sa.Column("source_filename", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'processing'"),
        ),
        sa.Column("row_count", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("error_message", sa.Text(), nullable=True),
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
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(LAYER_TYPE_IN, name=op.f("ck_gis_import_batches_layer_type_valid")),
        sa.CheckConstraint(
            "status IN ('processing', 'completed', 'failed')",
            name=op.f("ck_gis_import_batches_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_gis_import_batches_created_by"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_gis_import_batches_updated_by"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gis_import_batches")),
    )
    op.create_index(
        op.f("ix_gis_import_batches_layer_prefecture"),
        "gis_import_batches",
        ["layer_type", "prefecture_code"],
        unique=False,
    )

    op.create_table(
        "gis_features",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("layer_type", sa.String(length=32), nullable=False),
        sa.Column("prefecture_code", sa.String(length=2), nullable=False),
        sa.Column("mesh_code", sa.String(length=11), nullable=True),
        sa.Column(
            "geom",
            Geometry(
                geometry_type="GEOMETRY",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=False,
        ),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("import_batch_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(LAYER_TYPE_IN, name=op.f("ck_gis_features_layer_type_valid")),
        sa.ForeignKeyConstraint(
            ["import_batch_id"],
            ["gis_import_batches.id"],
            name=op.f("fk_gis_features_import_batch_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gis_features")),
    )
    op.create_index(
        op.f("ix_gis_features_layer_prefecture"),
        "gis_features",
        ["layer_type", "prefecture_code"],
        unique=False,
    )
    op.create_index(
        op.f("ix_gis_features_import_batch_id"),
        "gis_features",
        ["import_batch_id"],
        unique=False,
    )
    op.create_index(
        "ix_gis_features_geom", "gis_features", ["geom"], unique=False, postgresql_using="gist"
    )

    op.create_table(
        "project_gis_layers",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("layer_type", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "prefecture_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("bbox", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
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
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(LAYER_TYPE_IN, name=op.f("ck_project_gis_layers_layer_type_valid")),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_project_gis_layers_project_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_project_gis_layers_created_by"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_project_gis_layers_updated_by"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_gis_layers")),
        sa.UniqueConstraint(
            "project_id",
            "layer_type",
            name=op.f("uq_project_gis_layers_project_layer"),
        ),
    )


def downgrade() -> None:
    op.drop_table("project_gis_layers")
    op.drop_index("ix_gis_features_geom", table_name="gis_features", postgresql_using="gist")
    op.drop_index(op.f("ix_gis_features_import_batch_id"), table_name="gis_features")
    op.drop_index(op.f("ix_gis_features_layer_prefecture"), table_name="gis_features")
    op.drop_table("gis_features")
    op.drop_index(
        op.f("ix_gis_import_batches_layer_prefecture"), table_name="gis_import_batches"
    )
    op.drop_table("gis_import_batches")
