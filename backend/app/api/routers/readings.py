"""読み仮名・翻訳の高水準エンドポイント（API 設計 6-7）。

`translations` の低水準 CRUD は汎用ルータが担う。ここは
**「この停留所の読み」という単位**で扱う層で、GTFS-JP 移行の作業画面
（UI 設計 12章）が使う。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import CurrentAuth, DbSession, RequireDatasetAccess, RequireDatasetEditGtfs
from app.api.schemas.readings import (
    MissingReadingsResponse,
    ReadingDeleteResponse,
    ReadingListResponse,
    ReadingTargetsResponse,
    ReadingUpsertRequest,
    ReadingUpsertResponse,
)
from app.services import readings_service

router = APIRouter(prefix="/api/datasets", tags=["readings"])

LanguageQuery = Query(
    default=readings_service.READING_LANGUAGE,
    description=f"言語コード。既定は {readings_service.READING_LANGUAGE}（GTFS-JP の読み仮名）",
)


def _parse_int_list(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    try:
        return [int(item) for item in raw.split(",") if item.strip()]
    except ValueError as exc:
        from app.errors import ValidationError

        raise ValidationError(
            "record_pks は整数のカンマ区切りで指定してください。",
            details={"field": "record_pks", "value": raw},
        ) from exc


@router.get(
    "/{dataset_id}/readings/targets",
    response_model=ReadingTargetsResponse,
    summary="読み仮名の対象となるテーブル・列",
    description=(
        "どの列に読み仮名が必要かは**プロファイル依存**（設計書 A-5-5）。"
        "画面に列挙させず、ここから取得する。`language` を指定すると、対象ごとの"
        "欠落件数（`missing_count`）も返す（「⚪️の翻訳をつくる」入口用）。"
    ),
)
def list_targets(
    dataset: RequireDatasetAccess,
    db: DbSession,
    language: str | None = Query(default=None, description="指定すると欠落件数も返す"),
) -> ReadingTargetsResponse:
    targets = readings_service.reading_targets(dataset)
    counts = readings_service.target_missing_counts(db, dataset, language) if language else None
    return ReadingTargetsResponse(
        targets=[
            {
                "table": item.table,
                "field": item.field,
                "label": item.label,
                "requirement": item.requirement.value,
                "severity_if_missing": item.severity,
                "missing_count": counts[(item.table, item.field)] if counts is not None else None,
            }
            for item in targets
        ]
    )


@router.get(
    "/{dataset_id}/readings/missing",
    response_model=MissingReadingsResponse,
    summary="読み仮名が欠けているレコード",
    description=(
        "GTFS-JP 移行の作業一覧。ERROR（停留所名）を先に返す。"
        "件数が多い場合は打ち切り、`truncated` で知らせる。"
    ),
)
def list_missing(
    dataset: RequireDatasetAccess,
    db: DbSession,
    language: str = LanguageQuery,
    tables: str | None = Query(default=None, description="対象テーブル（カンマ区切り）"),
    field: str | None = Query(
        default=None,
        description=(
            "対象列を1つに絞る（例: stop_name）。同じテーブルに複数の対象列が"
            "ある場合に、テーブル指定だけでは混ざるのを避ける"
        ),
    ),
    limit: int = Query(
        default=readings_service.MISSING_LIMIT,
        ge=1,
        le=readings_service.MISSING_LIMIT,
    ),
) -> MissingReadingsResponse:
    table_list = [item.strip() for item in (tables or "").split(",") if item.strip()] or None

    return MissingReadingsResponse.model_validate(
        readings_service.missing_readings(
            db, dataset, language=language, tables=table_list, field=field, limit=limit
        )
    )


@router.get(
    "/{dataset_id}/readings",
    response_model=ReadingListResponse,
    summary="読み仮名の一括取得",
    description=(
        "`via` で**どちらの方式で解決されたか**を返す。"
        "record_id 方式と field_value 方式が併存すると前者が優先されるため、"
        "「入力したのに反映されない」の原因が分かるようにする（設計書 A-5-4）。"
    ),
)
def list_readings(
    dataset: RequireDatasetAccess,
    db: DbSession,
    table: str = Query(description="対象テーブル（例: stops）"),
    field: str = Query(description="対象列（例: stop_name）"),
    record_pks: str | None = Query(default=None, description="内部 pk のカンマ区切り"),
    languages: str | None = Query(default=None, description="言語コードのカンマ区切り"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> ReadingListResponse:
    language_list = [item.strip() for item in (languages or "").split(",") if item.strip()] or None

    return ReadingListResponse.model_validate(
        readings_service.list_readings(
            db,
            dataset,
            table=table,
            field=field,
            record_pks=_parse_int_list(record_pks),
            languages=language_list,
            limit=limit,
            offset=offset,
        )
    )


@router.get(
    "/{dataset_id}/readings/same-value",
    summary="同じ表記の行を数える（一括設定の判断材料）",
    description=(
        "**同じ名前の停留所は実データに普通にある**（同一停留所の複数の標柱、"
        "別ルートの同名停留所）。1 つ読みを入れるたびに同じ文字を打たせないため、"
        "画面は確定時に「まとめて設定しますか」と尋ねる。その材料を返す。\n\n"
        "`record_reading_count` は、その行だけの読み（`record_id` 方式）が既にある数。"
        "**`record_id` 方式は `field_value` 方式より優先される**ので、まとめても"
        "そこは変わらない（画面はその件数を添えて伝える）。"
    ),
)
def same_value(
    dataset: RequireDatasetAccess,
    db: DbSession,
    table: str = Query(description="対象テーブル（stops / routes …）"),
    field: str = Query(description="対象の列（stop_name …）"),
    record_pk: int = Query(description="基準にする行の内部 pk"),
    language: str = Query(
        default=readings_service.READING_LANGUAGE, description="読み仮名・翻訳の言語"
    ),
) -> dict[str, Any]:
    return readings_service.same_value_records(
        db,
        dataset,
        table=table,
        field=field,
        record_pk=record_pk,
        language=language,
    )


@router.put(
    "/{dataset_id}/readings",
    response_model=ReadingUpsertResponse,
    summary="読み仮名の登録・更新",
    description=(
        "`record_id` 方式が既定（同名の停留所に別の読みを付けられる）。"
        "`field_value` 方式は同じ表記すべてに一度で設定できる。"
    ),
    responses={422: {"description": "VALIDATION_ERROR（対象外の列・空文字）"}},
)
def upsert_reading(
    payload: ReadingUpsertRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> ReadingUpsertResponse:
    return ReadingUpsertResponse.model_validate(
        readings_service.upsert_reading(
            db,
            dataset,
            table=payload.table,
            field=payload.field,
            record_pk=payload.record_pk,
            language=payload.language,
            text=payload.text,
            method=payload.method,
            actor=auth.user,
        )
    )


@router.delete(
    "/{dataset_id}/readings",
    response_model=ReadingDeleteResponse,
    summary="読み仮名の削除",
    description="両方式の行があればどちらも消す（片方だけ残ると消したのに効いて見える）。",
)
def delete_reading(
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
    table: str = Query(description="対象テーブル"),
    field: str = Query(description="対象列"),
    record_pk: int = Query(description="内部 pk"),
    language: str = LanguageQuery,
) -> ReadingDeleteResponse:
    result: dict[str, Any] = readings_service.delete_reading(
        db,
        dataset,
        table=table,
        field=field,
        record_pk=record_pk,
        language=language,
        actor=auth.user,
    )
    return ReadingDeleteResponse.model_validate(result)
