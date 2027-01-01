"""運行日（services / calendar / calendar_dates）の閲覧（API 設計 6-5）。

`services` を ID の受け皿とする設計（設計書 D-7）を API にも反映する。
一覧は汎用ルータ（`/api/datasets/{ds}/services`）が扱い、ここは
**calendar と calendar_dates を合成した情報**だけを提供する。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import CurrentAuth, DbSession, RequireDatasetAccess, RequireDatasetEditGtfs
from app.api.schemas.calendar import (
    CalendarDatesRequest,
    CalendarWriteRequest,
    HolidayExceptionsRequest,
)
from app.services import calendar_service, holiday_service

router = APIRouter(prefix="/api/datasets", tags=["services"])

FromQuery = Query(default=None, alias="from", description="YYYYMMDD（必須）")
ToQuery = Query(default=None, alias="to", description="YYYYMMDD（必須）")
VersionQuery = Query(default=None, description="services の version（必須）")


@router.get(
    "/{dataset_id}/services/{pk}/detail",
    summary="運行日 ID の詳細（calendar と例外日を同梱）",
    description=(
        "汎用の単行取得と別に置く。calendar は 1:0..1、calendar_dates は 1:N で、"
        "画面が 3 回に分けて取ると表示が一貫しないため 1 回で返す。"
    ),
)
def get_service_detail(dataset: RequireDatasetAccess, pk: int, db: DbSession) -> dict[str, Any]:
    return calendar_service.service_detail(db, dataset, pk)


@router.get(
    "/{dataset_id}/services/{pk}/effective-dates",
    summary="運行日の展開結果",
    description=(
        "calendar の曜日設定と calendar_dates の例外をサーバ側で合成して返す。"
        "期間は必須で、最大 366 日（Calendar Editor はこの結果をそのまま描く）。"
    ),
    responses={422: {"description": "VALIDATION_ERROR（期間の指定漏れ・長すぎる期間）"}},
)
def get_effective_dates(
    dataset: RequireDatasetAccess,
    pk: int,
    db: DbSession,
    from_date: str | None = FromQuery,
    to_date: str | None = ToQuery,
) -> dict[str, Any]:
    start, end = calendar_service.parse_range(from_date, to_date)
    result = calendar_service.effective_dates(db, dataset, pk, from_date=start, to_date=end)
    return result.to_dict()


# =============================================================================
# 編集（要件24 / API 設計 6-5）。M6 で追加。
# =============================================================================
@router.put(
    "/{dataset_id}/services/{pk}/calendar",
    summary="曜日・期間の設定（作成も兼ねる）",
    description=(
        "`services` に対して `calendar` は 1:0..1 なので POST と PUT を分けない"
        "（利用者に作成か更新かを選ばせる意味が無い / API 設計 6-5）。"
    ),
    responses={409: {"description": "VERSION_CONFLICT"}, 422: {"description": "VALIDATION_ERROR"}},
)
def put_calendar(
    dataset: RequireDatasetEditGtfs,
    pk: int,
    payload: CalendarWriteRequest,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return calendar_service.put_calendar(
        db,
        dataset,
        pk,
        version=payload.version,
        weekdays=payload.weekdays(),
        start_date=payload.start_date,
        end_date=payload.end_date,
        actor=auth.user,
    )


@router.delete(
    "/{dataset_id}/services/{pk}/calendar",
    summary="曜日設定のみ削除（例外日は残す）",
    description=(
        "「特定日だけ運行する」形（calendar_dates のみ）へ変えるための操作。"
        "例外日が 1 件も無い状態では拒否する（運行日が消えてしまうため）。"
    ),
)
def delete_calendar(
    dataset: RequireDatasetEditGtfs,
    pk: int,
    auth: CurrentAuth,
    db: DbSession,
    version: int | None = VersionQuery,
) -> dict[str, Any]:
    return calendar_service.delete_calendar(db, dataset, pk, version=version, actor=auth.user)


@router.post(
    "/{dataset_id}/services/{pk}/calendar-dates",
    summary="例外日の一括登録（UPSERT）",
    description=(
        "**配列で受ける。** 祝日をまとめて除外する操作が実務の基本単位であり、"
        "1 日 1 リクエストは非現実的である（API 設計 6-5）。"
    ),
)
def upsert_calendar_dates(
    dataset: RequireDatasetEditGtfs,
    pk: int,
    payload: CalendarDatesRequest,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return calendar_service.upsert_calendar_dates(
        db,
        dataset,
        pk,
        version=payload.version,
        dates=[item.model_dump() for item in payload.dates],
        actor=auth.user,
    )


@router.delete(
    "/{dataset_id}/services/{pk}/calendar-dates/{target_date}",
    summary="例外日を 1 件削除",
)
def delete_calendar_date(
    dataset: RequireDatasetEditGtfs,
    pk: int,
    target_date: str,
    auth: CurrentAuth,
    db: DbSession,
    version: int | None = VersionQuery,
) -> dict[str, Any]:
    return calendar_service.delete_calendar_date(
        db, dataset, pk, target_date, version=version, actor=auth.user
    )


@router.get(
    "/{dataset_id}/calendar-overview",
    summary="カレンダー表示（日ごとの運行日と路線）",
    description=(
        "**Dataset 全体を 1 回で返す**（UI 設計 3-2）。カレンダーは 2 か月ぶんを"
        "一度に描くため、日ごとに問い合わせると 60 往復になる。 "
        "各日は「動いている運行日（`state` は `calendar` = 曜日設定どおり / "
        "`added` = 例外で運行）」と「その日に走る便が属する路線」を持つ。"
        "運行しない日は `services` が空配列になる（**運休を空欄と混ぜない**）。"
    ),
)
def get_calendar_overview(
    dataset: RequireDatasetAccess,
    db: DbSession,
    date_from: str = FromQuery,
    date_to: str = ToQuery,
) -> dict[str, Any]:
    start, end = calendar_service.parse_range(date_from, date_to)
    return calendar_service.calendar_overview(db, dataset, from_date=start, to_date=end)


# =============================================================================
# 祝日の一括設定
# =============================================================================
@router.get(
    "/{dataset_id}/holidays",
    summary="期間内の祝日一覧",
    description=(
        "**当てる前に何が入るか見せるための一覧**（UI 設計 7章）。日本の祝日を"
        "設定された出どころ（既定は内閣府の CSV）から取得して返す。"
        "`include_year_end=true` で年末年始（12/29〜1/3）も含める"
        "（法定祝日ではないので既定は含めない）。\n\n"
        "取得できないときは 503 `HOLIDAY_SOURCE_UNAVAILABLE`。**0 件として返さない** — "
        "「祝日が無い」と混ざると、運休のはずの日が運行のまま出力される。"
    ),
    responses={503: {"description": "HOLIDAY_SOURCE_UNAVAILABLE（外部の出どころに届かない）"}},
)
def list_holidays(
    dataset: RequireDatasetAccess,
    db: DbSession,
    date_from: str = FromQuery,
    date_to: str = ToQuery,
    include_year_end: bool = Query(default=False),
    refresh: bool = Query(default=False, description="覚えている祝日表を捨てて取り直す"),
) -> dict[str, Any]:
    start, end = calendar_service.parse_range(date_from, date_to)

    holidays = holiday_service.holidays_in_range(
        start, end, include_year_end=include_year_end, refresh=refresh
    )
    return {
        "from": date_from,
        "to": date_to,
        "include_year_end": include_year_end,
        "items": [
            {"date": item.date.strftime("%Y%m%d"), "name": item.name, "kind": item.kind}
            for item in holidays
        ],
    }


@router.post(
    "/{dataset_id}/holiday-exceptions",
    summary="祝日を運行日の例外として一括登録",
    description=(
        "**2 つの運行日へ同時に入れる**（UI 設計 7章）。実務の単位は「平日ダイヤは"
        "運休(2)、休日ダイヤは追加運行(1)」であり、片方だけ入ると**その日はどちらの"
        "ダイヤも走らない**（または二重に走る）。1 つのトランザクションで両方入れる。\n\n"
        "休日ダイヤを持たない事業者のために、どちらか一方だけの指定も許す。"
        "既にある例外日は `exception_type` を上書きする（UPSERT）。"
    ),
    responses={
        409: {"description": "DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR（期間・運行日の指定が不正 / 祝日 0 件）"},
        503: {"description": "HOLIDAY_SOURCE_UNAVAILABLE"},
    },
)
def apply_holiday_exceptions(
    dataset: RequireDatasetEditGtfs,
    payload: HolidayExceptionsRequest,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    start, end = calendar_service.parse_range(payload.date_from, payload.date_to)

    return calendar_service.apply_holidays(
        db,
        dataset,
        start=start,
        end=end,
        include_year_end=payload.include_year_end,
        closed_service_pk=payload.closed_service_pk,
        open_service_pk=payload.open_service_pk,
        refresh=payload.refresh,
        actor=auth.user,
    )


@router.post(
    "/{dataset_id}/calendar/sync-to-feed-info",
    summary="calendar.txt の期間を feed_info.txt に合わせる",
    description=(
        "この Dataset の calendar.txt 全行の start_date / end_date を、"
        "feed_info.txt の feed_start_date / feed_end_date に揃える。"
        "feed_info の有効期間だけ延ばしても calendar.txt の運行期間が古いままだと、"
        "その範囲外の日は運行しない扱いになってしまうため。"
    ),
    responses={
        409: {"description": "DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR（feed_info の有効期間が未設定）"},
    },
)
def sync_calendar_to_feed_info(
    dataset: RequireDatasetEditGtfs, auth: CurrentAuth, db: DbSession
) -> dict[str, int]:
    updated = calendar_service.sync_calendar_to_feed_info(db, dataset, actor=auth.user)
    return {"updated": updated}
