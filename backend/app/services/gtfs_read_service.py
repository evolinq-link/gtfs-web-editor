"""GTFS テーブルの閲覧（API 設計 6-1 / 1-6）。

Router から見た入口はこの 2 つだけである。

    list_rows(...)  → 一覧（オフセット or キーセット）
    get_row(...)    → 単行

**19 テーブルを 1 つの実装で扱う。** テーブルごとに Service を書くと、
ページング・ソート・フィルタの扱いがテーブル単位で微妙にずれる。
違いは `app/gtfs/spec`（列の定義）と `app/gtfs/tables`（DB 側の事実）に
データとして持たせ、コードは 1 本にする。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.api.params import FilterExpr, SortKey
from app.errors import NotFoundError, ValidationError
from app.gtfs.spec import get_spec
from app.gtfs.spec.types import FileSpec
from app.gtfs.tables import TableInfo, get_table
from app.models.dataset import Dataset
from app.repositories import gtfs_repository
from app.repositories.list_query import ColumnResolver, build_statement
from app.repositories.pagination import MAX_PAGE_SIZE, normalize_page_params
from app.services import validation_service


@dataclass(frozen=True, slots=True)
class ListResult:
    items: list[dict[str, Any]]
    page: int
    page_size: int
    total: int | None
    has_more: bool
    sort: str | None
    next_cursor: int | None = None


def table_spec(info: TableInfo, profile: str) -> FileSpec | None:
    """このテーブルの列定義を得る。

    優先順は 3 段ある。

      1. 指定プロファイルの spec（必須区分がプロファイル依存のため）
      2. 基底プロファイル（第3版）の spec — プロファイルから除外された
         旧版専用ファイルでも、データとしては存在しうるので閲覧できる必要がある
      3. 登録簿が持つ内部テーブルの定義（`services` / 設計書 D-7）
    """
    file_spec = get_spec(profile).get_table(info.name)
    if file_spec is None:
        file_spec = get_spec("gtfs_jp_3").get_table(info.name)
    if file_spec is None:
        file_spec = info.virtual_spec
    return file_spec


def resolve_table(dataset: Dataset, name: str) -> tuple[TableInfo, ColumnResolver]:
    """テーブル名から登録簿と列解決器を作る。

    プロファイルは Dataset の設定に従う（設計書 A-5-6）。同じ `stops` でも
    `gtfs_jp_4` では `stop_name` が必須、`international` では任意になるため、
    **必須マークの真実はサーバ側にある**。
    """
    info = get_table(name)
    if info is None:
        raise NotFoundError(
            f"テーブルが見つかりません: {name}",
            details={"table": name},
        )

    profile = validation_service.resolve_profile(dataset)
    file_spec = table_spec(info, profile)
    if file_spec is None:
        raise NotFoundError(
            f"このプロファイルでは扱えないテーブルです: {name}",
            details={"table": name, "profile": profile},
        )

    return info, ColumnResolver(info=info, file_spec=file_spec)


def list_rows(
    session: Session,
    dataset: Dataset,
    table: str,
    *,
    page: int | None = None,
    page_size: int | None = None,
    sort: tuple[SortKey, ...] = (),
    filters: tuple[FilterExpr, ...] = (),
    keyword: str | None = None,
    fields: tuple[str, ...] = (),
    after: int | None = None,
    parent_pk: int | None = None,
) -> ListResult:
    """一覧を返す。

    巨大テーブル（`keyset_only`）では `page` を受け付けない。要件36 の
    「全件取得の禁止」を**API の形で守れないようにする**ため、深い OFFSET を
    そもそも表現できなくしている（API 設計 6-4）。
    """
    info, resolver = resolve_table(dataset, table)

    if info.keyset_only and page is not None:
        raise ValidationError(
            "このテーブルはカーソル（after）でページングします。page は使えません。",
            code="INVALID_PAGINATION",
            details={"table": info.name, "use": "after", "max_page_size": MAX_PAGE_SIZE},
        )

    if after is not None and page is not None:
        raise ValidationError(
            "page と after は併用できません。",
            code="INVALID_PAGINATION",
            details={"table": info.name},
        )

    statement = build_statement(
        resolver,
        dataset_id=dataset.id,
        filters=filters,
        keyword=keyword,
        sort=sort,
        parent_pk=parent_pk,
    )

    resolved_page, resolved_size = normalize_page_params(page, page_size)
    sort_text = ",".join(str(key) for key in sort) if sort else None
    estimated = dataset.row_counts.get(info.name) if isinstance(dataset.row_counts, dict) else None

    if info.keyset_only or after is not None:
        from app.repositories.list_query import apply_keyset

        if info.keyset_only and sort:
            raise ValidationError(
                "このテーブルはカーソルページングのため任意の並び替えには対応していません。",
                code="INVALID_SORT_FIELD",
                http_status=400,
                details={"field": "sort", "value": sort_text},
            )
        keyset_statement = apply_keyset(resolver, statement, after)
        rows, has_more = gtfs_repository.fetch_keyset(
            session, keyset_statement, page_size=resolved_size
        )
        items = gtfs_repository.serialize_rows(
            session, rows, resolver, dataset_id=dataset.id, fields=fields
        )
        next_cursor = items[-1]["pk"] if items and has_more else None
        return ListResult(
            items=items,
            page=1,
            page_size=resolved_size,
            # 巨大テーブルの絞り込み後 COUNT は打たない（API 設計 1-6）
            # 親で絞り込んだ場合も Dataset 全体の推定件数は使わない。
            total=(estimated if not (filters or keyword or parent_pk is not None) else None),
            has_more=has_more,
            sort=sort_text,
            next_cursor=next_cursor,
        )

    result = gtfs_repository.fetch_page(
        session,
        statement,
        page=resolved_page,
        page_size=resolved_size,
        estimated_rows=estimated,
        has_filters=bool(filters or keyword or parent_pk is not None),
    )
    items = gtfs_repository.serialize_rows(
        session, result.items, resolver, dataset_id=dataset.id, fields=fields
    )

    return ListResult(
        items=items,
        page=result.page,
        page_size=result.page_size,
        total=result.total,
        has_more=result.has_more,
        sort=sort_text,
    )


def get_row(
    session: Session,
    dataset: Dataset,
    table: str,
    pk: int,
) -> dict[str, Any]:
    """単行を取得する。Dataset をまたいだ pk 指定は 404 にする。"""
    info, resolver = resolve_table(dataset, table)

    statement = build_statement(resolver, dataset_id=dataset.id)
    pk_attr = getattr(info.model, info.pk_attr)
    row = session.scalars(statement.order_by(None).where(pk_attr == pk).limit(1)).first()

    if row is None:
        raise NotFoundError(
            "対象が見つかりません。",
            details={"table": info.name, "pk": pk},
        )

    items = gtfs_repository.serialize_rows(session, [row], resolver, dataset_id=dataset.id)
    return items[0]


def get_model_row(
    session: Session,
    dataset: Dataset,
    table: str,
    pk: int,
) -> Any:
    """モデルのまま単行を取得する（他 Service が続きの処理をする場合）。"""
    info, resolver = resolve_table(dataset, table)
    statement = build_statement(resolver, dataset_id=dataset.id)
    pk_attr = getattr(info.model, info.pk_attr)
    row = session.scalars(statement.order_by(None).where(pk_attr == pk).limit(1)).first()
    if row is None:
        raise NotFoundError("対象が見つかりません。", details={"table": info.name, "pk": pk})
    return row


__all__ = [
    "ListResult",
    "get_model_row",
    "get_row",
    "list_rows",
    "resolve_table",
    "table_spec",
]
