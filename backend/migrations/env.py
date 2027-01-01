"""Alembic の実行環境。

要点:
  - 接続先は `DATABASE_URL` から読む。alembic.ini に書かない（要件46）
  - PostGIS が作る内部テーブル（spatial_ref_sys 等）を autogenerate の対象外にする。
    除外しないと、モデルに無いテーブルとして毎回 drop_table が提案される
  - geoalchemy2 の `render_item` を使う。これが無いと生成された Migration が
    `geoalchemy2.types.Geometry(...)` を参照するのに import 文を出力せず、
    実行時に NameError になる
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from geoalchemy2 import alembic_helpers
from sqlalchemy import engine_from_config, pool

from app.config import get_settings

# autogenerate は `app.models` で import されたモデルしか見ない。
# 新しいモデルを追加したら app/models/__init__.py へ足す。
from app.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

config.set_main_option("sqlalchemy.url", get_settings().database_url)

target_metadata = Base.metadata


def include_object(
    obj: object, name: str | None, type_: str, reflected: bool, compare_to: object
) -> bool:
    """autogenerate / check の対象を絞る。

    PostGIS は `spatial_ref_sys` などを、`postgis_tiger_geocoder` は `edges` /
    `featnames` など数十のテーブルを同じ DB に作る。これらを除外しないと
    autogenerate が毎回「削除されたテーブル」として drop_table を提案する。

    除外テーブル名を列挙する方式は採らない。拡張が増えるたびに一覧を更新する
    必要があり、更新漏れが「Migration に巨大な drop_table が混入する」という
    危険な形で現れる。代わりに **モデルで宣言していない既存テーブルは常に無視
    する** 方式にする。Alembic が作っていないものを Alembic が消そうとしない、
    という不変条件になる。

    副作用として「モデルからテーブルを削除したのに Migration を書き忘れた」
    ケースは検出できない。テーブルの削除は必ず手で Migration を書く運用とする。
    """
    if type_ == "table" and reflected and name not in target_metadata.tables:
        return False
    # PostGIS が張る空間インデックス（idx_ 接頭辞）も対象外にする
    return not (type_ == "index" and name is not None and name.startswith("idx_") and reflected)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        render_item=alembic_helpers.render_item,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            render_item=alembic_helpers.render_item,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
