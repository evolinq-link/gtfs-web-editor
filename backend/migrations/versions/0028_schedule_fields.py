"""GTFS Schedule の項目、ライセンス、国際標準出力を追加する。"""

# ruff: noqa: S608
# SQL identifiers below come from migration constants.
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

_TARGETS = "'gtfs_jp_4', 'gtfs_jp_3', 'as_imported'"
_DURATION_FIELDS = ("safe_duration_factor", "safe_duration_offset")


def _export_checks(targets: str) -> None:
    for table, column in (("datasets", "export_target_spec"), ("exports", "target_spec")):
        name = op.f(f"ck_{table}_{column}_valid")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} IN ({targets})")


def upgrade() -> None:
    _export_checks(f"{_TARGETS}, 'international'")
    op.add_column("stops", sa.Column("stop_access", sa.SmallInteger(), nullable=True))
    op.create_check_constraint(op.f("ck_stops_stop_access_valid"), "stops", "stop_access IN (0, 1)")
    op.execute(
        """
        UPDATE stops
           SET stop_access = (btrim(extra_fields ->> 'stop_access'))::smallint,
               extra_fields = extra_fields - 'stop_access'
         WHERE btrim(extra_fields ->> 'stop_access') IN ('0', '1')
        """
    )
    for name in _DURATION_FIELDS:
        op.add_column("trips", sa.Column(name, sa.Double(), nullable=True))
        op.execute(
            sa.text(
                f"""
                WITH parsed AS (
                    SELECT pk, CASE WHEN btrim(extra_fields ->> '{name}')
                                      ~ '^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][+-]?[0-9]+)?$'
                                      AND length(btrim(extra_fields ->> '{name}')) <= 128
                                      AND pg_input_is_valid(
                                          btrim(extra_fields ->> '{name}'), 'double precision'
                                      )
                                    THEN (extra_fields ->> '{name}')::double precision END AS value
                      FROM trips
                     WHERE extra_fields ? '{name}'
                )
                UPDATE trips AS t
                   SET {name} = parsed.value,
                       extra_fields = t.extra_fields - '{name}'
                  FROM parsed
                 WHERE t.pk = parsed.pk AND parsed.value IS NOT NULL
                """
            )
        )

    op.create_table(
        "licenses",
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.BigInteger(),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("licensed_table_name", sa.Text()),
        sa.Column("license_spdx_id", sa.Text()),
        sa.Column("custom_license_url", sa.Text()),
        sa.Column("extra_fields", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.UniqueConstraint(
            "dataset_id",
            "licensed_table_name",
            name="uq_licenses_dataset_table",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_licenses_dataset_id", "licenses", ["dataset_id"])


def downgrade() -> None:
    op.execute(
        "UPDATE datasets SET export_target_spec = NULL WHERE export_target_spec = 'international'"
    )
    op.execute("UPDATE exports SET target_spec = 'as_imported' WHERE target_spec = 'international'")
    _export_checks(_TARGETS)
    op.drop_table("licenses")
    for table, name in (("stops", "stop_access"), *(("trips", item) for item in _DURATION_FIELDS)):
        op.execute(
            f"""
            UPDATE {table}
               SET extra_fields = extra_fields || jsonb_build_object('{name}', {name}::text)
             WHERE {name} IS NOT NULL
            """
        )
        op.drop_column(table, name)
