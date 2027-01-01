"""GTFS テーブルの閲覧・編集エンドポイント（API 設計 6-1〜6-4）。

**1 つのルータで 19 テーブルを扱う。** URL は設計 1-2 のとおり
`/api/datasets/{ds}/{resource}` で、リソース名は登録簿（`GtfsResource`）と
照合し、未知の名前は 404 にする。

このルータは **main.py で最後に登録する**。`/api/datasets/{ds}/summary` の
ような固定パスと同じ形なので、先に登録すると固定パスを飲み込んでしまう
（`test_dataset_subpaths_are_not_shadowed` が検査する）。

編集は 3 つの規則を必ず通す。

  1. 更新・削除は `version` 必須（楽観ロック / API 設計 1-7）
  2. 参照されている行は既定で削除しない（要件16 / API 設計 1-8）
  3. すべての書き込みを `audit_logs` に残す（要件26）

これらは Service 層（`gtfs_write_service`）が担保する。Router は権限と
入力の受け渡しだけを行う（要件51-7）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Path, Query, Request, Response, status

from app.api.deps import CurrentAuth, DbSession, RequireDatasetAccess, RequireDatasetEditGtfs
from app.api.params import parse_fields, parse_filters, parse_sort
from app.api.schemas.gtfs import (
    DeleteResponse,
    NextIdResponse,
    ReferencesResponse,
    RowResponse,
    TableListResponse,
)
from app.errors import NotFoundError
from app.gtfs.tables import JP_PREFIX, JP_RESOURCE_NAMES, RESOURCES, GtfsResource
from app.repositories.pagination import MAX_PAGE_SIZE
from app.services import (
    gtfs_read_service,
    gtfs_write_service,
    id_suggest_service,
)

router = APIRouter(prefix="/api/datasets", tags=["gtfs"])

# 旧版 JP 拡張は `/api/datasets/{ds}/jp/{name}` に置く（API 設計 6-9）。
#
# **別のルータにするのは登録順のためである。** `/{ds}/jp/offices` は汎用の
# `/{ds}/{resource}/{pk}` と同じ 3 セグメントなので、汎用より後に登録すると
# `pk="offices"` と解釈されて 422 になる。`main.py` はこちらを先に登録する
# （`test_dataset_subpaths_are_not_shadowed` が検査する）。
jp_router = APIRouter(prefix="/api/datasets", tags=["gtfs-jp"])

# 編集の補助（新規行の初期値）。固定パスなので汎用ルートより先に登録する。
helper_router = APIRouter(prefix="/api/datasets", tags=["gtfs"])

_RESOURCE_NAMES = [item.value for item in GtfsResource]

ResourcePath = Path(
    description="テーブルのリソース名。有効な値: " + " / ".join(_RESOURCE_NAMES),
)

JpResourcePath = Path(
    description="旧版 JP 拡張のリソース名。有効な値: " + " / ".join(JP_RESOURCE_NAMES),
)


def _table_of(resource: str) -> str:
    """リソース名 → テーブル名。未知の名前は 404。

    列挙型の path パラメータにすると FastAPI が 422 を返すが、「そのテーブルは
    無い」は入力の型の問題ではないので 404 にする（API 設計 6-1 の表）。
    """
    info = RESOURCES.get(resource)
    if info is None:
        raise NotFoundError(
            f"テーブルが見つかりません: {resource}",
            details={"resource": resource, "available": _RESOURCE_NAMES},
        )
    return info.name


def _jp_resource(name: str) -> str:
    """`jp/` を付けた完全なリソース名。未知の名前は 404。

    汎用ルートは 1 セグメントしか受けないため、`jp/offices` のような値が
    そこから届くことはない。JP の入口をここだけに限る。
    """
    resource = f"{JP_PREFIX}{name}"
    if resource not in RESOURCES:
        raise NotFoundError(
            f"テーブルが見つかりません: {resource}",
            details={"resource": resource, "available": list(JP_RESOURCE_NAMES)},
        )
    return resource


PageQuery = Query(default=None, ge=1, description="1 起点。巨大テーブルでは使えない")
PageSizeQuery = Query(default=None, ge=1, le=MAX_PAGE_SIZE, description=f"最大 {MAX_PAGE_SIZE}")
SortQuery = Query(
    default=None, description="カンマ区切り。先頭の - で降順（例: -stop_name,stop_id）"
)
KeywordQuery = Query(default=None, description="横断キーワード検索。対象列は spec の定義に従う")
FieldsQuery = Query(default=None, description="返す列の絞り込み（カンマ区切り）")
AfterQuery = Query(default=None, description="キーセットページングのカーソル（前ページ末尾の pk）")


def _to_response(result: gtfs_read_service.ListResult) -> TableListResponse:
    return TableListResponse(
        items=result.items,
        page=result.page,
        page_size=result.page_size,
        total=result.total,
        has_more=result.has_more,
        sort=result.sort,
        next_cursor=result.next_cursor,
    )


# -----------------------------------------------------------------------------
# 汎用一覧・単行
# -----------------------------------------------------------------------------
@router.get(
    "/{dataset_id}/{resource}",
    response_model=TableListResponse,
    summary="GTFS テーブルの一覧",
    description=(
        "全テーブル共通の一覧 API（API 設計 1-6）。"
        "列の定義・並び替え可否・許可演算子は `/api/spec/tables/{table}` が返す。"
        "stop-times / shape-points はカーソルページング必須。"
    ),
    responses={
        404: {"description": "NOT_FOUND（Dataset またはテーブルが存在しない）"},
        422: {"description": "VALIDATION_ERROR / INVALID_PAGINATION"},
    },
)
def list_rows(
    dataset: RequireDatasetAccess,
    db: DbSession,
    request: Request,
    resource: str = ResourcePath,
    page: int | None = PageQuery,
    page_size: int | None = PageSizeQuery,
    sort: str | None = SortQuery,
    q: str | None = KeywordQuery,
    fields: str | None = FieldsQuery,
    after: int | None = AfterQuery,
) -> TableListResponse:
    table = _table_of(resource)

    result = gtfs_read_service.list_rows(
        db,
        dataset,
        table,
        page=page,
        page_size=page_size,
        sort=parse_sort(sort),
        # 予約語以外のクエリは列フィルタとして解釈する（API 設計 1-6）
        filters=parse_filters(dict(request.query_params)),
        keyword=q,
        fields=parse_fields(fields),
        after=after,
    )
    return _to_response(result)


@router.get(
    "/{dataset_id}/{resource}/{pk}",
    response_model=RowResponse,
    summary="GTFS テーブルの単行",
    description="参照は展開形、未解決参照は raw_*_id に残る（API 設計 6-1）。",
)
def get_row(
    dataset: RequireDatasetAccess,
    pk: int,
    db: DbSession,
    resource: str = ResourcePath,
) -> RowResponse:
    table = _table_of(resource)
    return RowResponse.model_validate(gtfs_read_service.get_row(db, dataset, table, pk))


# -----------------------------------------------------------------------------
# 巨大テーブルの入口（API 設計 6-4）
# -----------------------------------------------------------------------------
@router.get(
    "/{dataset_id}/trips/{trip_pk}/stop-times",
    response_model=TableListResponse,
    summary="この Trip の停車時刻",
    description=(
        "1 Trip 分をまとめて返す（数十〜数百行）。Trip Editor が 1 リクエストで"
        "表を描けるようにするため。"
    ),
)
def list_trip_stop_times(
    dataset: RequireDatasetAccess,
    trip_pk: int,
    db: DbSession,
    page_size: int | None = PageSizeQuery,
    after: int | None = AfterQuery,
) -> TableListResponse:
    # Trip の存在確認（Dataset をまたいだ pk 指定を 404 にする）
    gtfs_read_service.get_model_row(db, dataset, "trips", trip_pk)

    result = gtfs_read_service.list_rows(
        db,
        dataset,
        "stop_times",
        page_size=page_size or MAX_PAGE_SIZE,
        after=after,
        parent_pk=trip_pk,
    )
    return _to_response(result)


@router.get(
    "/{dataset_id}/shapes/{shape_pk}/points",
    response_model=TableListResponse,
    summary="この Shape の点列",
)
def list_shape_points(
    dataset: RequireDatasetAccess,
    shape_pk: int,
    db: DbSession,
    page_size: int | None = PageSizeQuery,
    after: int | None = AfterQuery,
) -> TableListResponse:
    gtfs_read_service.get_model_row(db, dataset, "shapes", shape_pk)

    result = gtfs_read_service.list_rows(
        db,
        dataset,
        "shape_points",
        page_size=page_size or MAX_PAGE_SIZE,
        after=after,
        parent_pk=shape_pk,
    )
    return _to_response(result)


# -----------------------------------------------------------------------------
# 編集（API 設計 6-1）。M6 で追加。
# -----------------------------------------------------------------------------
@router.post(
    "/{dataset_id}/{resource}",
    response_model=RowResponse,
    status_code=status.HTTP_201_CREATED,
    summary="GTFS テーブルへ行を追加",
    description=(
        "列は spec の名前で指定する。参照列は `<列名>_pk`（例: parent_station_pk）。"
        "仕様に無い列は extra_fields に入れる（要件6）。"
    ),
    responses={
        409: {"description": "DUPLICATE_GTFS_ID / DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR（必須列の欠落・型不一致・参照先なし）"},
    },
)
def create_row(
    dataset: RequireDatasetEditGtfs,
    payload: dict[str, Any],
    auth: CurrentAuth,
    db: DbSession,
    response: Response,
    resource: str = ResourcePath,
) -> RowResponse:
    table = _table_of(resource)

    row = gtfs_write_service.create_row(db, dataset, table, payload, actor=auth.user)
    response.headers["Location"] = f"/api/datasets/{dataset.id}/{resource}/{row['pk']}"
    return RowResponse.model_validate(row)


@router.patch(
    "/{dataset_id}/{resource}/{pk}",
    response_model=RowResponse,
    summary="GTFS テーブルの行を更新",
    description="`version` 必須。不一致なら 409 VERSION_CONFLICT に現在値を載せて返す。",
    responses={
        409: {"description": "VERSION_CONFLICT / DUPLICATE_GTFS_ID / DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR"},
    },
)
def update_row(
    dataset: RequireDatasetEditGtfs,
    pk: int,
    payload: dict[str, Any],
    auth: CurrentAuth,
    db: DbSession,
    resource: str = ResourcePath,
) -> RowResponse:
    table = _table_of(resource)

    row = gtfs_write_service.update_row(db, dataset, table, pk, payload, actor=auth.user)
    return RowResponse.model_validate(row)


@router.get(
    "/{dataset_id}/{resource}/{pk}/references",
    response_model=ReferencesResponse,
    summary="この行を参照しているデータ",
    description=(
        "削除の前に何が消えるかを示すために使う（要件16）。"
        "`cascade_allowed: false` のテーブルがあると、その参照は cascade でも消せない。"
    ),
)
def row_references(
    dataset: RequireDatasetAccess,
    pk: int,
    db: DbSession,
    resource: str = ResourcePath,
) -> ReferencesResponse:
    table = _table_of(resource)
    return ReferencesResponse.model_validate(
        gtfs_write_service.references_of(db, dataset, table, pk)
    )


@router.delete(
    "/{dataset_id}/{resource}/{pk}",
    response_model=DeleteResponse,
    summary="GTFS テーブルの行を削除",
    description=(
        "`version` 必須。参照がある場合は 409 REFERENCED を返す。"
        "`cascade` に**消してよいテーブル名を明示**した場合のみ連鎖削除する"
        "（`cascade=true` のような曖昧な指定は受け付けない / API 設計 1-8）。"
    ),
    responses={
        409: {"description": "REFERENCED / VERSION_CONFLICT / TOO_MANY_ROWS"},
        422: {"description": "VALIDATION_ERROR（version 欠落）"},
    },
)
def delete_row(
    dataset: RequireDatasetEditGtfs,
    pk: int,
    auth: CurrentAuth,
    db: DbSession,
    resource: str = ResourcePath,
    version: int | None = Query(default=None, description="表示時点の version（必須）"),
    cascade: str | None = Query(
        default=None,
        description="連鎖削除してよいテーブル名（カンマ区切り）。例: transfers,pathways",
    ),
) -> DeleteResponse:
    table = _table_of(resource)

    cascade_tables = {item.strip() for item in (cascade or "").split(",") if item.strip()}
    result = gtfs_write_service.delete_row(
        db,
        dataset,
        table,
        pk,
        version=version,
        cascade=cascade_tables,
        actor=auth.user,
    )
    return DeleteResponse.model_validate(result)


# -----------------------------------------------------------------------------
# 編集の補助（API 設計 6-11）
# -----------------------------------------------------------------------------
@helper_router.get(
    "/{dataset_id}/new-row-defaults",
    response_model=NextIdResponse,
    summary="新規行の初期値（ID と事業者情報）",
    description=(
        "手でフィードを作るときに `+ 新規` の入力欄へ置く値。2 種類が混ざる。 "
        "**次の GTFS ID**: サーバで数える（画面は 1 ページ分しか持っていないため）。"
        "`stops` は `parent_pk` を与えると標柱の枝番（`1_01` と `stop_code=01`）を返す。"
        "`stop_times` は `parent_pk`（便の pk）を与えると、その便の中で次の"
        "`stop_sequence` を返す（GTFS ID を持たないため ID の提案とは別扱い）。"
        "`stop_id` を与えると（入力中の ID）、ID は提案せず `stop_code` だけを返す。"
        "提案できない場合は空（`WEEKDAY` のような ID を機械が延長しない）。 "
        "**事業者情報**: Project に保存した会社概要（設計書 E-10）を "
        "`agency` / `feed_info` / `attributions` / `jp_agency_info` の列へ配る。"
        "**既にある行は書き換えない**（初期値であって参照ではない）。"
    ),
)
def new_row_defaults(
    dataset: RequireDatasetAccess,
    db: DbSession,
    table: str = Query(description="テーブル名（spec の `table`。例: stops）"),
    parent_pk: int | None = Query(
        default=None,
        description=(
            "stops なら親（停留所）の pk（標柱の枝番を返す）。"
            "stop_times なら便（trip）の pk（次の stop_sequence を返す）"
        ),
    ),
    stop_id: str | None = Query(
        default=None,
        description=(
            "入力中の ID。stops のみ。**ID は提案せず、そこから決まる `stop_code` "
            "だけを返す**（作成時にサーバが埋める値を保存前に見せるため）"
        ),
    ),
) -> NextIdResponse:
    values = id_suggest_service.new_row_defaults(
        db, dataset, table, parent_pk=parent_pk, typed_id=stop_id
    )
    return NextIdResponse(table=table, values=values)


# -----------------------------------------------------------------------------
# 旧版 JP 拡張（API 設計 6-9 / 設計書 D-14）
# -----------------------------------------------------------------------------
# **汎用の処理をそのまま使う。** 旧版だからといって別の読み書きを書くと、
# 楽観ロックや Audit の抜けた実装が増える。ここにあるのは URL の付け替えだけで、
# 中身は上の 6 つと同一である。
#
# `agency_jp.txt` / `routes_jp.txt` は親（agency / routes）の pk を主キーに
# 持つ 1:0..1 のテーブルなので、作成時は参照列に親を指定する
# （`{"agency_id_pk": 12, ...}`）。二重作成は 409 ROW_EXISTS で返る。
@jp_router.get(
    "/{dataset_id}/jp/{name}",
    response_model=TableListResponse,
    summary="旧版 JP 拡張テーブルの一覧",
    description="第4.0版のデータでは空になる（設計書 D-14）。列の定義は spec に従う。",
)
def jp_list_rows(
    dataset: RequireDatasetAccess,
    db: DbSession,
    request: Request,
    name: str = JpResourcePath,
    page: int | None = PageQuery,
    page_size: int | None = PageSizeQuery,
    sort: str | None = SortQuery,
    q: str | None = KeywordQuery,
    fields: str | None = FieldsQuery,
    after: int | None = AfterQuery,
) -> TableListResponse:
    return list_rows(
        dataset,
        db,
        request,
        resource=_jp_resource(name),
        page=page,
        page_size=page_size,
        sort=sort,
        q=q,
        fields=fields,
        after=after,
    )


@jp_router.get(
    "/{dataset_id}/jp/{name}/{pk}",
    response_model=RowResponse,
    summary="旧版 JP 拡張テーブルの単行",
)
def jp_get_row(
    dataset: RequireDatasetAccess,
    pk: int,
    db: DbSession,
    name: str = JpResourcePath,
) -> RowResponse:
    return get_row(dataset, pk, db, resource=_jp_resource(name))


@jp_router.post(
    "/{dataset_id}/jp/{name}",
    response_model=RowResponse,
    status_code=status.HTTP_201_CREATED,
    summary="旧版 JP 拡張テーブルへ行を追加",
    description=(
        "旧版で Export する Dataset のために編集を開く（設計書 D-14）。"
        "`agency-info` / `route-info` は親 1 件につき 1 行で、"
        "二重作成は 409 ROW_EXISTS。"
    ),
    responses={
        409: {"description": "ROW_EXISTS / DUPLICATE_GTFS_ID / DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR"},
    },
)
def jp_create_row(
    dataset: RequireDatasetEditGtfs,
    payload: dict[str, Any],
    auth: CurrentAuth,
    db: DbSession,
    response: Response,
    name: str = JpResourcePath,
) -> RowResponse:
    return create_row(dataset, payload, auth, db, response, resource=_jp_resource(name))


@jp_router.patch(
    "/{dataset_id}/jp/{name}/{pk}",
    response_model=RowResponse,
    summary="旧版 JP 拡張テーブルの行を更新",
    description="`version` 必須（汎用の更新と同じ規則）。",
)
def jp_update_row(
    dataset: RequireDatasetEditGtfs,
    pk: int,
    payload: dict[str, Any],
    auth: CurrentAuth,
    db: DbSession,
    name: str = JpResourcePath,
) -> RowResponse:
    return update_row(dataset, pk, payload, auth, db, resource=_jp_resource(name))


@jp_router.get(
    "/{dataset_id}/jp/{name}/{pk}/references",
    response_model=ReferencesResponse,
    summary="この行を参照しているデータ",
)
def jp_row_references(
    dataset: RequireDatasetAccess,
    pk: int,
    db: DbSession,
    name: str = JpResourcePath,
) -> ReferencesResponse:
    return row_references(dataset, pk, db, resource=_jp_resource(name))


@jp_router.delete(
    "/{dataset_id}/jp/{name}/{pk}",
    response_model=DeleteResponse,
    summary="旧版 JP 拡張テーブルの行を削除",
    description="`version` 必須。旧版の行を消しても親（agency / routes）は残る。",
)
def jp_delete_row(
    dataset: RequireDatasetEditGtfs,
    pk: int,
    auth: CurrentAuth,
    db: DbSession,
    name: str = JpResourcePath,
    version: int | None = Query(default=None, description="表示時点の version（必須）"),
    cascade: str | None = Query(default=None, description="連鎖削除してよいテーブル名"),
) -> DeleteResponse:
    return delete_row(
        dataset,
        pk,
        auth,
        db,
        resource=_jp_resource(name),
        version=version,
        cascade=cascade,
    )
