"""PostgreSQL `COPY` によるバルク投入（要件36）。

`INSERT` を 1 行ずつ発行すると 100 万行で数分かかる。`COPY FROM STDIN` なら
同じ行数を数秒で入れられる。psycopg3 の `cursor.copy()` を使う。

`RETURNING` が使えないため、投入した行の pk を知りたい場合は
別途 SELECT する。ID マップの構築はそのために行う。
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from typing import Any

from sqlalchemy.orm import Session

from app.logging import get_logger

logger = get_logger(__name__)

# 1 回の COPY で送る行数。大きすぎるとメモリ、小さすぎるとオーバーヘッド。
DEFAULT_BATCH_SIZE = 20_000


def _quote_identifier(name: str) -> str:
    """識別子を安全に引用する。

    テーブル名・列名はすべてアプリ内の定義（`gtfs/spec` と loader の plan）
    由来で外部入力ではないが、二重引用符のエスケープは行う。
    """
    escaped = name.replace('"', '""')
    return f'"{escaped}"'


def copy_rows(
    session: Session,
    table: str,
    columns: Sequence[str],
    rows: Iterator[Sequence[Any]],
) -> int:
    """行を COPY で投入する。戻り値は投入行数。

    `rows` はイテレータで受ける。数百万行を一度にリスト化しない（要件36）。
    psycopg の COPY は内部でバッファリングするため、こちら側での
    バッチ分割は不要である。
    """
    if not columns:
        raise ValueError("COPY する列がありません。")

    column_list = ", ".join(_quote_identifier(name) for name in columns)
    statement = f"COPY {_quote_identifier(table)} ({column_list}) FROM STDIN"

    # SQLAlchemy の Session から DBAPI 接続を取り出す。
    # psycopg3 の COPY は DBAPI レベルの機能なので ORM 経由では扱えない。
    # SQLAlchemy の型定義は汎用 DBAPI を想定しており psycopg 固有の
    # `copy()` を知らないため、ここだけ型を緩める。
    dbapi_connection: Any = session.connection().connection
    total = 0

    with dbapi_connection.cursor() as cursor, cursor.copy(statement) as copy:
        for row in rows:
            copy.write_row(row)
            total += 1

    logger.debug(
        "copied rows",
        extra={"extra_fields": {"table": table, "rows": total}},
    )
    return total


EMPTY_JSONB = "{}"


def as_jsonb(value: dict[str, Any] | None) -> str:
    """JSONB 列へ COPY するための表現。

    psycopg の COPY は dict を jsonb へ自動変換しないため、JSON 文字列にする。
    PostgreSQL 側が jsonb としてパースする。

    **空の場合は定数を返す。** 未知列を持たないフィードでは全行が空であり、
    `stop_times` の数百万行に `json.dumps({})` を掛けると実測で数秒かかる
    （プロファイルで上位に出た）。
    """
    if not value:
        return EMPTY_JSONB
    return json.dumps(value, ensure_ascii=False)
