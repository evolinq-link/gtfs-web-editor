"""バス停時刻表・マイ時刻表（コミュニティバス向け機能）。

**時刻表は表示専用（読み取り）。** 停留所・便の内容は既存の編集画面で直す。
ここでは「通る便を、方向・運行日パターンごとにまとめて見せる／PDF・Excel
にする」ことだけを行う。**Free プランでも使える一般機能**（`RequireDatasetAccess`
のみで足り、料金プランのゲートは無い）。
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Response
from sqlalchemy import select

from app.api.deps import DbSession, RequireDatasetAccess
from app.api.headers import attachment_disposition
from app.api.schemas.timetable import MyTimetableRequest, StopTimetableRead
from app.errors import ValidationError
from app.gtfs.writer.timetable_excel import (
    render_my_timetable_excel,
    render_stop_timetable_excel,
)
from app.gtfs.writer.timetable_pdf import (
    MyTimetableItem,
    render_my_timetable_pdf,
    render_stop_timetable_pdf,
)
from app.models.dataset import Dataset
from app.models.gtfs.optional import FeedInfo
from app.services import timetable_service
from app.services.timetable_service import RouteDirectionGroup, StopTimetable

router = APIRouter(prefix="/api/datasets", tags=["timetable"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _find_group(timetable: StopTimetable, group_key: str) -> RouteDirectionGroup:
    for group in timetable.groups:
        if group.group_key == group_key:
            return group
    raise ValidationError(
        f"{timetable.stop_name or timetable.stop_id} にその系統・方向の便がありません。",
        details={"stop_pk": timetable.stop_pk, "group_key": group_key},
    )


def _feed_version(db: DbSession, dataset: Dataset) -> str | None:
    """掲示物の「改正日」に出す `feed_info.feed_version`。

    日付そのものではなく事業者が自由に書く欄（「2026年4月ダイヤ改正」等）
    だが、この製品ではダイヤ改正の呼び名として運用されることが多い。
    複数行を許容する表なので（`feed_info` に UNIQUE を張らない設計）、
    最初の 1 行（`feed-info` 一覧 API と同じ並び順）を使う。
    """
    feed_info = (
        db.execute(select(FeedInfo).where(FeedInfo.dataset_id == dataset.id).order_by(FeedInfo.pk))
        .scalars()
        .first()
    )
    return feed_info.feed_version if feed_info else None


@router.get(
    "/{dataset_id}/stops/{stop_pk}/timetable",
    response_model=StopTimetableRead,
    summary="バス停時刻表（画面表示用）",
    description="停留所を通る便を、系統・方向・運行日パターンごとにまとめる。",
)
def get_stop_timetable(
    stop_pk: int, dataset: RequireDatasetAccess, db: DbSession
) -> StopTimetableRead:
    timetable = timetable_service.get_stop_timetable(db, dataset, stop_pk)
    return StopTimetableRead.from_domain(timetable)


@router.get(
    "/{dataset_id}/stops/{stop_pk}/timetable.pdf",
    summary="バス停時刻表（掲示用 PDF）",
    responses={200: {"content": {"application/pdf": {}}}},
)
def get_stop_timetable_pdf(stop_pk: int, dataset: RequireDatasetAccess, db: DbSession) -> Response:
    timetable = timetable_service.get_stop_timetable(db, dataset, stop_pk)
    pdf_bytes = render_stop_timetable_pdf(
        timetable, generated_on=date.today(), revision_label=_feed_version(db, dataset)
    )
    filename = f"timetable_{timetable.stop_id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": attachment_disposition(filename)},
    )


@router.get(
    "/{dataset_id}/stops/{stop_pk}/timetable.xlsx",
    summary="バス停時刻表（Excel）",
    responses={200: {"content": {XLSX_MEDIA_TYPE: {}}}},
)
def get_stop_timetable_excel(
    stop_pk: int, dataset: RequireDatasetAccess, db: DbSession
) -> Response:
    timetable = timetable_service.get_stop_timetable(db, dataset, stop_pk)
    excel_bytes = render_stop_timetable_excel(
        timetable, generated_on=date.today(), revision_label=_feed_version(db, dataset)
    )
    filename = f"timetable_{timetable.stop_id}.xlsx"
    return Response(
        content=excel_bytes,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": attachment_disposition(filename)},
    )


@router.post(
    "/{dataset_id}/my-timetable/pdf",
    summary="マイ時刻表（複数の停留所・系統をまとめた PDF）",
    description="利用者が選んだ停留所・系統・方向の組み合わせを 1 部の PDF にまとめる。",
    responses={
        200: {"content": {"application/pdf": {}}},
        422: {"description": "VALIDATION_ERROR（存在しない系統・方向の組み合わせ）"},
    },
)
def get_my_timetable_pdf(
    payload: MyTimetableRequest, dataset: RequireDatasetAccess, db: DbSession
) -> Response:
    items: list[MyTimetableItem] = []
    for entry in payload.items:
        timetable = timetable_service.get_stop_timetable(db, dataset, entry.stop_pk)
        group = _find_group(timetable, entry.group_key)
        items.append(
            MyTimetableItem(stop_name=timetable.stop_name or timetable.stop_id, group=group)
        )

    pdf_bytes = render_my_timetable_pdf(
        payload.title, items, generated_on=date.today(), revision_label=_feed_version(db, dataset)
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="my_timetable.pdf"'},
    )


@router.post(
    "/{dataset_id}/my-timetable/xlsx",
    summary="マイ時刻表（Excel）",
    description="利用者が選んだ停留所・系統・方向の組み合わせを 1 冊の Excel にまとめる。",
    responses={
        200: {"content": {XLSX_MEDIA_TYPE: {}}},
        422: {"description": "VALIDATION_ERROR（存在しない系統・方向の組み合わせ）"},
    },
)
def get_my_timetable_excel(
    payload: MyTimetableRequest, dataset: RequireDatasetAccess, db: DbSession
) -> Response:
    items: list[MyTimetableItem] = []
    for entry in payload.items:
        timetable = timetable_service.get_stop_timetable(db, dataset, entry.stop_pk)
        group = _find_group(timetable, entry.group_key)
        items.append(
            MyTimetableItem(stop_name=timetable.stop_name or timetable.stop_id, group=group)
        )

    excel_bytes = render_my_timetable_excel(
        payload.title, items, generated_on=date.today(), revision_label=_feed_version(db, dataset)
    )
    return Response(
        content=excel_bytes,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="my_timetable.xlsx"'},
    )


__all__ = ["router"]
