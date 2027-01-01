"""一覧クエリの共通実装。API 設計 1-6 の契約をここに閉じる。

**`total` を常に返さない**のが重要な点である。数百万行の stop_times に絞り込みを
かけた `COUNT(*)` は実用的な時間で終わらない。API 設計 1-6 では以下を契約として
定めた。

  - フィルタなし  … キャッシュ値または実測値
  - フィルタあり・大規模テーブル … `total` は null、`has_more` のみ保証

その判断をここで一元化する。各 Repository が独自に COUNT を書くと、
うっかり巨大テーブルで COUNT する実装が混入する。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

# ページサイズの上限（API 設計 14章）
MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50

# この行数を超えるテーブルでは、フィルタ付き COUNT を行わない。
COUNT_ROW_LIMIT = 100_000


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    page: int
    page_size: int
    total: int | None
    has_more: bool


def normalize_page_params(page: int | None, page_size: int | None) -> tuple[int, int]:
    resolved_page = max(page or 1, 1)
    resolved_size = min(max(page_size or DEFAULT_PAGE_SIZE, 1), MAX_PAGE_SIZE)
    return resolved_page, resolved_size


def paginate[T](
    session: Session,
    statement: Select[tuple[T]],
    *,
    page: int,
    page_size: int,
    count: bool = True,
) -> Page[T]:
    """オフセットページングを適用して 1 ページ分を取得する。

    `page_size + 1` 件を読んで `has_more` を判定する。COUNT を打たずに
    「次があるか」を知れるため、`count=False` でも「次へ」ボタンが機能する。
    """
    offset = (page - 1) * page_size

    rows = list(session.scalars(statement.offset(offset).limit(page_size + 1)).unique().all())
    has_more = len(rows) > page_size
    items = rows[:page_size]

    total: int | None = None
    if count:
        total = count_statement(session, statement)

    return Page(items=items, page=page, page_size=page_size, total=total, has_more=has_more)


def count_statement(session: Session, statement: Select[Any]) -> int:
    """SELECT 文の件数。

    ORDER BY / LIMIT を外してから数える。ORDER BY が残ると、集約に不要な
    ソートで実行計画が悪化する。
    """
    counted = statement.order_by(None).limit(None).offset(None)
    subquery = counted.subquery()
    return session.scalar(select(func.count()).select_from(subquery)) or 0


def should_count(estimated_rows: int | None) -> bool:
    """このテーブルで COUNT を打ってよいか。

    `estimated_rows` は Dataset の行数キャッシュ（設計書 E-3 の `row_counts`）
    から渡す。None なら不明なので安全側に倒して数えない。
    """
    if estimated_rows is None:
        return False
    return estimated_rows <= COUNT_ROW_LIMIT
