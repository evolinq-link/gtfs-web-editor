"""一覧応答のスキーマ。API 設計 1-6。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Query
from pydantic import BaseModel, Field

from app.repositories.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, Page

PageParam = Annotated[int, Query(ge=1, description="1 起点のページ番号")]
PageSizeParam = Annotated[
    int,
    Query(ge=1, le=MAX_PAGE_SIZE, description=f"1 ページの件数（最大 {MAX_PAGE_SIZE}）"),
]


class PageResponse[T](BaseModel):
    items: list[T]
    page: int
    page_size: int
    total: int | None = Field(
        default=None,
        description=(
            "総件数。大規模テーブルへ絞り込みをかけた場合は null になる。"
            "null のときはページ番号ジャンプを提供せず has_more で送りを判断する。"
        ),
    )
    has_more: bool


def to_page_response[Model, Schema](
    page: Page[Model], serializer: type[Schema]
) -> PageResponse[Schema]:
    """Repository の Page を API 応答へ変換する。"""
    return PageResponse[Schema](
        items=[serializer.model_validate(item) for item in page.items],  # type: ignore[attr-defined]
        page=page.page,
        page_size=page.page_size,
        total=page.total,
        has_more=page.has_more,
    )


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "PageParam",
    "PageResponse",
    "PageSizeParam",
    "to_page_response",
]
