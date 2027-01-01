"""運行日の合成（API 設計 6-5）。

`calendar` の曜日設定と `calendar_dates` の例外を**サーバ側で合成**する。

この計算をフロントに置くと、Export・Validation・UI の 3 箇所に同じ規則が
分散する。GTFS の運行日判定は「曜日 × 期間 − 除外日 + 追加日」で、
境界（期間外の追加日をどう扱うか）に解釈の余地があるため、実装が分かれると
画面と Export で運行日が食い違う。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError, ValidationError
from app.gtfs.gtfs_time import format_date, parse_date
from app.models.dataset import Dataset
from app.models.gtfs.core import Calendar, CalendarDate, Route, Service, Trip
from app.models.gtfs.optional import FeedInfo
from app.models.user import User
from app.services import audit_service, dataset_service, holiday_service

# 期間指定の上限（API 設計 6-5）。1 年 + 1 日
MAX_RANGE_DAYS = 366

# calendar の曜日列（月曜=0 の順に並べる。date.weekday() と対応させる）
WEEKDAY_ATTRS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

# calendar_dates.exception_type
EXCEPTION_ADDED = 1
EXCEPTION_REMOVED = 2


@dataclass(slots=True)
class EffectiveDates:
    from_date: date
    to_date: date
    dates: list[date] = field(default_factory=list)
    excluded: list[dict[str, str]] = field(default_factory=list)
    added: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "from": format_date(self.from_date),
            "to": format_date(self.to_date),
            "dates": [format_date(item) for item in self.dates],
            "count": len(self.dates),
            "excluded": self.excluded,
            "added": self.added,
        }


def parse_range(raw_from: str | None, raw_to: str | None) -> tuple[date, date]:
    """期間指定を解釈する。**必須**（API 設計 6-5）。

    省略を許すと「全期間を展開する」ことになり、10 年分の calendar で
    3,650 件の配列を返す。UI が必要とするのは表示中の月だけである。
    """
    if not raw_from or not raw_to:
        raise ValidationError(
            "from と to（YYYYMMDD）を指定してください。",
            details={"field": "from" if not raw_from else "to"},
        )

    try:
        start = parse_date(raw_from)
        end = parse_date(raw_to)
    except Exception as exc:
        raise ValidationError(
            "from / to は YYYYMMDD 形式で指定してください。",
            details={"from": raw_from, "to": raw_to},
        ) from exc

    if start is None or end is None:
        raise ValidationError("from と to を指定してください。")

    if end < start:
        raise ValidationError(
            "to が from より前の日付です。",
            details={"from": raw_from, "to": raw_to},
        )

    span = (end - start).days + 1
    if span > MAX_RANGE_DAYS:
        raise ValidationError(
            f"期間が長すぎます（最大 {MAX_RANGE_DAYS} 日 / 指定 {span} 日）。",
            details={"max_days": MAX_RANGE_DAYS, "days": span},
        )

    return start, end


def get_service(
    session: Session, dataset: Dataset, pk: int, *, for_update: bool = False
) -> Service:
    statement = select(Service).where(Service.pk == pk, Service.dataset_id == dataset.id)
    if for_update:
        statement = statement.with_for_update()
    service = session.execute(statement).scalar_one_or_none()
    if service is None:
        raise NotFoundError("運行日 ID が見つかりません。", details={"pk": pk})
    return service


def service_detail(session: Session, dataset: Dataset, pk: int) -> dict[str, Any]:
    """`calendar` と `calendar_dates` を同梱した詳細（API 設計 6-5）。"""
    service = get_service(session, dataset, pk)

    calendar = session.execute(
        select(Calendar).where(Calendar.service_pk == pk)
    ).scalar_one_or_none()

    dates = session.execute(
        select(CalendarDate.date, CalendarDate.exception_type)
        .where(CalendarDate.service_pk == pk)
        .order_by(CalendarDate.date)
    ).all()

    trip_count = session.scalar(select(func.count()).select_from(Trip).where(Trip.service_pk == pk))

    calendar_payload: dict[str, Any] | None = None
    if calendar is not None:
        calendar_payload = {attr: getattr(calendar, attr) for attr in WEEKDAY_ATTRS}
        calendar_payload["start_date"] = format_date(calendar.start_date)
        calendar_payload["end_date"] = format_date(calendar.end_date)

    return {
        "pk": service.pk,
        "service_id": service.service_id,
        # calendar / calendar_dates のどちらに由来するか（設計書 D-7）
        "source": service.source,
        "calendar": calendar_payload,
        "calendar_dates": [
            {"date": format_date(item[0]), "exception_type": item[1]} for item in dates
        ],
        "trip_count": trip_count or 0,
        "version": service.version,
    }


def effective_dates(
    session: Session,
    dataset: Dataset,
    pk: int,
    *,
    from_date: date,
    to_date: date,
) -> EffectiveDates:
    """指定期間の運行日を展開する。

    合成規則（GTFS 仕様 / 設計書 D-7）:

      1. `calendar` の曜日フラグが 1 で、かつ `start_date`〜`end_date` の内側
      2. `calendar_dates` の `exception_type=2` は**除外**（1 より強い）
      3. `calendar_dates` の `exception_type=1` は**追加**（calendar の期間外でも運行する）

    3 が重要である。祝日ダイヤのように「calendar を持たず追加日だけの
    service」が実在し、期間で先に絞ると 1 日も返らなくなる。
    """
    get_service(session, dataset, pk)

    calendar = session.execute(
        select(Calendar).where(Calendar.service_pk == pk)
    ).scalar_one_or_none()

    exceptions = {
        item[0]: item[1]
        for item in session.execute(
            select(CalendarDate.date, CalendarDate.exception_type).where(
                CalendarDate.service_pk == pk,
                CalendarDate.date >= from_date,
                CalendarDate.date <= to_date,
            )
        ).all()
    }

    weekday_flags: tuple[int, ...] = ()
    if calendar is not None:
        weekday_flags = tuple(int(getattr(calendar, attr) or 0) for attr in WEEKDAY_ATTRS)

    result = EffectiveDates(from_date=from_date, to_date=to_date)

    current = from_date
    while current <= to_date:
        exception = exceptions.get(current)

        by_calendar = False
        if calendar is not None and weekday_flags:
            within_period = True
            if calendar.start_date is not None and current < calendar.start_date:
                within_period = False
            if calendar.end_date is not None and current > calendar.end_date:
                within_period = False
            by_calendar = within_period and weekday_flags[current.weekday()] == 1

        if exception == EXCEPTION_REMOVED:
            if by_calendar:
                # 「運行日だったが例外で運休」だけを除外として報告する。
                # もともと運行日でない日を並べても作業の手がかりにならない。
                result.excluded.append(
                    {"date": format_date(current), "reason": "calendar_dates_removed"}
                )
        elif exception == EXCEPTION_ADDED:
            result.dates.append(current)
            if not by_calendar:
                result.added.append(
                    {"date": format_date(current), "reason": "calendar_dates_added"}
                )
        elif by_calendar:
            result.dates.append(current)

        current += timedelta(days=1)

    return result


def service_day_counts(session: Session, dataset: Dataset) -> dict[int, int]:
    """service ごとの例外日数。一覧の補助表示に使う。

    運行日数そのものは期間展開が必要なので一覧では返さない（重い）。
    「例外日が設定されているか」だけを出して詳細へ誘導する。
    """
    rows = session.execute(
        select(CalendarDate.service_pk, func.count())
        .join(Service, Service.pk == CalendarDate.service_pk)
        .where(Service.dataset_id == dataset.id)
        .group_by(CalendarDate.service_pk)
    ).all()
    return {int(service_pk): int(count) for service_pk, count in rows}


__all__ = [
    "MAX_RANGE_DAYS",
    "WEEKDAY_ATTRS",
    "EffectiveDates",
    "delete_calendar",
    "delete_calendar_date",
    "effective_dates",
    "get_service",
    "parse_range",
    "put_calendar",
    "service_day_counts",
    "service_detail",
    "upsert_calendar_dates",
]


# =============================================================================
# 編集（要件24 / API 設計 6-5）。M6 で追加。
# =============================================================================
def _check_version(service: Service, expected: int | None) -> None:
    """楽観ロック。`calendar` / `calendar_dates` は services の version で守る。

    どちらも services に従属する行（FK が CASCADE）であり、独立した version を
    持たせると「曜日を変えたが例外日は古い」という半端な状態を検出できない。
    """
    if expected is None:
        raise ValidationError("version を指定してください。", details={"field": "version"})
    if service.version != expected:
        raise ConflictError(
            "この運行日は他の利用者によって更新されています。",
            code="VERSION_CONFLICT",
            details={
                "expected_version": expected,
                "current_version": service.version,
                "current": {"pk": service.pk, "service_id": service.service_id},
            },
        )


def put_calendar(
    session: Session,
    dataset: Dataset,
    pk: int,
    *,
    version: int | None,
    weekdays: dict[str, int],
    start_date: str,
    end_date: str,
    actor: User | None = None,
) -> dict[str, Any]:
    """曜日と期間を設定する（作成も兼ねる）。

    `POST` と `PUT` を分けないのは、`services` に対して `calendar` が 1:0..1
    であり、利用者に「作成か更新か」を選ばせる意味が無いためである
    （API 設計 6-5）。
    """
    dataset_service.ensure_editable(dataset)
    service = get_service(session, dataset, pk, for_update=True)
    _check_version(service, version)

    start = parse_date(start_date)
    end = parse_date(end_date)
    if start is None or end is None:
        raise ValidationError(
            "start_date / end_date は YYYYMMDD で指定してください。",
            details={"start_date": start_date, "end_date": end_date},
        )
    if end < start:
        raise ValidationError(
            "end_date が start_date より前です。",
            details={"start_date": start_date, "end_date": end_date},
        )

    values: dict[str, Any] = {}
    for attr in WEEKDAY_ATTRS:
        raw = weekdays.get(attr, 0)
        if raw not in (0, 1):
            raise ValidationError(
                f"{attr} は 0 または 1 で指定してください。",
                details={"field": attr, "value": raw},
            )
        values[attr] = int(raw)

    calendar = session.execute(
        select(Calendar).where(Calendar.service_pk == pk)
    ).scalar_one_or_none()

    before: dict[str, Any] | None = None
    if calendar is None:
        calendar = Calendar(
            service_pk=pk,
            dataset_id=dataset.id,
            start_date=start,
            end_date=end,
            extra_fields={},
            **values,
        )
        session.add(calendar)
        created = True
    else:
        before = {attr: getattr(calendar, attr) for attr in WEEKDAY_ATTRS}
        before["start_date"] = format_date(calendar.start_date)
        before["end_date"] = format_date(calendar.end_date)
        for attr, value in values.items():
            setattr(calendar, attr, value)
        calendar.start_date = start
        calendar.end_date = end
        created = False

    # `source` は calendar / calendar_dates のどちらに由来するか（設計書 D-7）
    service.source = "both" if service.source == "calendar_dates" else "calendar"
    service.version += 1
    if actor is not None:
        service.updated_by = actor.id
    session.flush()

    audit_service.record(
        session,
        action="CREATE" if created else "UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="calendar",
        entity_id=pk,
        entity_gtfs_id=service.service_id,
        summary=(f"運行日 {service.service_id} の曜日・期間を設定（{start_date}〜{end_date}）"),
        before=before,
        after={**values, "start_date": start_date, "end_date": end_date},
    )

    if created:
        _bump_row_counts(session, dataset, {"calendar": 1})

    return service_detail(session, dataset, pk)


def delete_calendar(
    session: Session,
    dataset: Dataset,
    pk: int,
    *,
    version: int | None,
    actor: User | None = None,
) -> dict[str, Any]:
    """`calendar` 行だけを消す（例外日は残す）。

    「特定日だけ運行する service」は calendar を持たず calendar_dates だけを
    持つ形が正当である（設計書 D-7）。その形へ変えるための操作。
    """
    dataset_service.ensure_editable(dataset)
    service = get_service(session, dataset, pk, for_update=True)
    _check_version(service, version)

    calendar = session.execute(
        select(Calendar).where(Calendar.service_pk == pk)
    ).scalar_one_or_none()
    if calendar is None:
        raise NotFoundError("この運行日には曜日設定がありません。", details={"pk": pk})

    has_dates = (
        session.scalar(
            select(func.count()).select_from(CalendarDate).where(CalendarDate.service_pk == pk)
        )
        or 0
    )
    if not has_dates:
        raise ValidationError(
            "曜日設定を消すと運行日が 1 日も無くなります。例外日を追加してから消してください。",
            details={"pk": pk, "hint": "calendar_dates を先に登録する"},
        )

    session.delete(calendar)
    service.source = "calendar_dates"
    service.version += 1
    if actor is not None:
        service.updated_by = actor.id
    session.flush()
    _bump_row_counts(session, dataset, {"calendar": -1})

    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        dataset=dataset,
        entity_type="calendar",
        entity_id=pk,
        entity_gtfs_id=service.service_id,
        summary=f"運行日 {service.service_id} の曜日設定を削除（例外日のみの運行に変更）",
    )

    return service_detail(session, dataset, pk)


def upsert_calendar_dates(
    session: Session,
    dataset: Dataset,
    pk: int,
    *,
    version: int | None,
    dates: list[dict[str, Any]],
    actor: User | None = None,
) -> dict[str, Any]:
    """例外日をまとめて登録する（UPSERT）。

    **配列で受ける。** 祝日をまとめて除外する操作が実務の基本単位であり、
    1 日 1 リクエストは非現実的である（API 設計 6-5）。既存日と重複したら
    `exception_type` を上書きする。
    """
    dataset_service.ensure_editable(dataset)
    service = get_service(session, dataset, pk, for_update=True)
    _check_version(service, version)

    if not dates:
        raise ValidationError("dates が空です。", details={"field": "dates"})
    if len(dates) > MAX_RANGE_DAYS:
        raise ValidationError(
            f"一度に登録できるのは {MAX_RANGE_DAYS} 件までです。",
            details={"count": len(dates), "limit": MAX_RANGE_DAYS},
        )

    parsed: dict[date, int] = {}
    for item in dates:
        raw_date = item.get("date")
        exception_type = item.get("exception_type")
        if exception_type not in (EXCEPTION_ADDED, EXCEPTION_REMOVED):
            raise ValidationError(
                "exception_type は 1（運行）または 2（運休）です。",
                details={"field": "exception_type", "value": exception_type},
            )
        value = parse_date(str(raw_date))
        if value is None:
            raise ValidationError(
                "date は YYYYMMDD で指定してください。",
                details={"field": "date", "value": raw_date},
            )
        parsed[value] = int(exception_type)

    existing = {
        row.date: row
        for row in session.scalars(
            select(CalendarDate).where(
                CalendarDate.service_pk == pk, CalendarDate.date.in_(list(parsed))
            )
        ).all()
    }

    created = 0
    updated = 0
    for value, exception_type in parsed.items():
        row = existing.get(value)
        if row is None:
            session.add(
                CalendarDate(
                    service_pk=pk,
                    dataset_id=dataset.id,
                    date=value,
                    exception_type=exception_type,
                    extra_fields={},
                )
            )
            created += 1
        elif row.exception_type != exception_type:
            row.exception_type = exception_type
            updated += 1

    service.source = "both" if service.source == "calendar" else "calendar_dates"
    service.version += 1
    if actor is not None:
        service.updated_by = actor.id
    session.flush()
    _bump_row_counts(session, dataset, {"calendar_dates": created})

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="calendar_dates",
        entity_id=pk,
        entity_gtfs_id=service.service_id,
        summary=(
            f"運行日 {service.service_id} の例外日を更新（追加 {created} 件 / 変更 {updated} 件）"
        ),
        after={"created": created, "updated": updated},
    )

    return service_detail(session, dataset, pk)


def delete_calendar_date(
    session: Session,
    dataset: Dataset,
    pk: int,
    target: str,
    *,
    version: int | None,
    actor: User | None = None,
) -> dict[str, Any]:
    """例外日 1 件を削除する。"""
    dataset_service.ensure_editable(dataset)
    service = get_service(session, dataset, pk, for_update=True)
    _check_version(service, version)

    value = parse_date(target)
    if value is None:
        raise ValidationError(
            "日付は YYYYMMDD で指定してください。",
            details={"field": "date", "value": target},
        )

    row = session.execute(
        select(CalendarDate).where(CalendarDate.service_pk == pk, CalendarDate.date == value)
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("この例外日はありません。", details={"date": target})

    session.delete(row)
    service.version += 1
    if actor is not None:
        service.updated_by = actor.id
    session.flush()
    _bump_row_counts(session, dataset, {"calendar_dates": -1})

    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        dataset=dataset,
        entity_type="calendar_dates",
        entity_id=pk,
        entity_gtfs_id=service.service_id,
        summary=f"運行日 {service.service_id} の例外日 {target} を削除",
    )

    return service_detail(session, dataset, pk)


def apply_holidays(
    session: Session,
    dataset: Dataset,
    *,
    start: date,
    end: date,
    include_year_end: bool,
    closed_service_pk: int | None,
    open_service_pk: int | None,
    refresh: bool = False,
    actor: User | None = None,
) -> dict[str, Any]:
    """祝日を運行日の例外としてまとめて入れる（要件12 / UI 設計 7章）。

    実務の単位は**2 つの運行日への同時反映**である。「平日ダイヤは運休(2)、
    休日ダイヤは追加運行(1)」を 1 回の操作で済ませる。片方だけ入って終わると
    **その日はどちらのダイヤも走らない（または二重に走る）** ため、
    **1 つのトランザクションで両方入れる。**

    どちらか一方だけを指定することもできる（休日ダイヤを持たない事業者）。
    両方省略は誤操作なので断る。
    """
    dataset_service.ensure_editable(dataset)

    if closed_service_pk is None and open_service_pk is None:
        raise ValidationError(
            "運休にする運行日と追加運行にする運行日の少なくとも一方を指定してください。",
            details={"field": "closed_service_pk"},
        )
    if closed_service_pk is not None and closed_service_pk == open_service_pk:
        # 同じ運行日を運休かつ追加運行にはできない（あとに書いた方が勝つだけ）
        raise ValidationError(
            "同じ運行日を運休と追加運行の両方に指定できません。",
            details={"field": "open_service_pk"},
        )

    holidays = holiday_service.holidays_in_range(
        start, end, include_year_end=include_year_end, refresh=refresh
    )
    if not holidays:
        raise ValidationError(
            "指定した期間に祝日がありません。",
            details={"from": format_date(start), "to": format_date(end)},
        )

    dates = [format_date(item.date) for item in holidays]
    applied: dict[str, Any] = {
        "from": format_date(start),
        "to": format_date(end),
        "include_year_end": include_year_end,
        "dates": [
            {"date": format_date(item.date), "name": item.name, "kind": item.kind}
            for item in holidays
        ],
        "services": [],
    }

    for pk, exception_type in (
        (closed_service_pk, EXCEPTION_REMOVED),
        (open_service_pk, EXCEPTION_ADDED),
    ):
        if pk is None:
            continue
        service = get_service(session, dataset, pk)
        detail = upsert_calendar_dates(
            session,
            dataset,
            pk,
            # **画面に版を持たせない。** ここは「いまの内容へ足す」操作であり、
            # 2 つの運行日それぞれの版を送らせるのは操作に見合わない。同じ日を
            # 二重に入れても UPSERT なので、取り違えても内容は壊れない。
            # 直前に読んだ版をそのまま渡す（同一トランザクション内）
            version=service.version,
            dates=[{"date": value, "exception_type": exception_type} for value in dates],
            actor=actor,
        )
        applied["services"].append(
            {
                "pk": pk,
                "service_id": service.service_id,
                "exception_type": exception_type,
                "calendar_dates": len(detail.get("calendar_dates", [])),
            }
        )

    return applied


def sync_calendar_to_feed_info(
    session: Session, dataset: Dataset, *, actor: User | None = None
) -> int:
    """calendar.txt 全行の start_date / end_date を feed_info.txt に揃える。

    feed_info の有効期間だけ延ばして calendar.txt の運行期間を古いまま
    放置すると、calendar 側の期間で運行が打ち切られる（GTFS の解釈は
    両者の積）。feed_info の有効期間を変更した利用者が、その場で
    calendar.txt へも反映できるようにする（呼び出し側で確認を取ってから
    呼ぶ想定）。
    """
    dataset_service.ensure_editable(dataset)

    feed_info = (
        session.execute(
            select(FeedInfo).where(FeedInfo.dataset_id == dataset.id).order_by(FeedInfo.pk)
        )
        .scalars()
        .first()
    )
    if feed_info is None or feed_info.feed_start_date is None or feed_info.feed_end_date is None:
        raise ValidationError(
            "feed_info.txt に有効期間（feed_start_date / feed_end_date）が設定されていません。"
        )

    calendars = (
        session.execute(select(Calendar).where(Calendar.dataset_id == dataset.id)).scalars().all()
    )

    updated = 0
    for calendar in calendars:
        if (
            calendar.start_date == feed_info.feed_start_date
            and calendar.end_date == feed_info.feed_end_date
        ):
            continue

        service = get_service(session, dataset, calendar.service_pk, for_update=True)
        before = {
            "start_date": format_date(calendar.start_date),
            "end_date": format_date(calendar.end_date),
        }
        calendar.start_date = feed_info.feed_start_date
        calendar.end_date = feed_info.feed_end_date
        service.version += 1
        if actor is not None:
            service.updated_by = actor.id
        updated += 1

        audit_service.record(
            session,
            action="UPDATE",
            actor=actor,
            dataset=dataset,
            entity_type="calendar",
            entity_id=calendar.service_pk,
            entity_gtfs_id=service.service_id,
            summary=f"feed_info.txt の有効期間に合わせて運行日 {service.service_id} の期間を更新",
            before=before,
            after={
                "start_date": format_date(feed_info.feed_start_date),
                "end_date": format_date(feed_info.feed_end_date),
            },
        )

    session.flush()
    return updated


def calendar_overview(
    session: Session,
    dataset: Dataset,
    *,
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    """期間内の各日について「どの運行日が動き、どの路線が走るか」を返す。

    **Dataset 全体を 1 回で返す**（UI 設計 3-2）。カレンダーは 60 日ぶんを
    一度に描くので、日ごとに問い合わせると 60 往復になる。運行日ごとに
    `effective_dates` を呼ぶ形にもしない（運行日 × 期間の往復が増える）。

    合成規則は `effective_dates` と同じ（曜日フラグ × 期間、例外の追加・除外）。
    **同じ規則を 2 度書かないため、判定は `_service_runs_on` に寄せている。**

    路線は「その日に走る便が属する路線」であり、便を持たない運行日は
    路線 0 件になる（それも事実として返す — 空欄と「路線が無い」を混ぜない）。
    """
    if to_date < from_date:
        raise ValidationError("to は from 以降にしてください。", details={"field": "to"})
    if (to_date - from_date).days + 1 > MAX_RANGE_DAYS:
        raise ValidationError(
            f"期間が長すぎます（{MAX_RANGE_DAYS} 日まで）。",
            details={"field": "to", "limit": MAX_RANGE_DAYS},
        )

    services = session.scalars(
        select(Service).where(Service.dataset_id == dataset.id).order_by(Service.service_id)
    ).all()
    if not services:
        return {
            "from": format_date(from_date),
            "to": format_date(to_date),
            "routes": [],
            "services": [],
            "days": [],
        }

    calendars = {
        row.service_pk: row
        for row in session.scalars(select(Calendar).where(Calendar.dataset_id == dataset.id)).all()
    }

    exceptions: dict[int, dict[date, int]] = {}
    for service_pk, value, exception_type in session.execute(
        select(CalendarDate.service_pk, CalendarDate.date, CalendarDate.exception_type)
        .join(Service, Service.pk == CalendarDate.service_pk)
        .where(
            Service.dataset_id == dataset.id,
            CalendarDate.date >= from_date,
            CalendarDate.date <= to_date,
        )
    ).all():
        exceptions.setdefault(service_pk, {})[value] = int(exception_type)

    # 運行日 → その運行日の便が属する路線（便数つき）。**1 回の集計で済ませる。**
    routes_by_service: dict[int, list[dict[str, Any]]] = {}
    all_routes: dict[int, dict[str, Any]] = {}
    for service_pk, route_pk, route_id, short_name, long_name, trip_count in session.execute(
        select(
            Trip.service_pk,
            Route.pk,
            Route.route_id,
            Route.route_short_name,
            Route.route_long_name,
            func.count(),
        )
        .join(Route, Route.pk == Trip.route_pk)
        .where(Trip.dataset_id == dataset.id)
        .group_by(
            Trip.service_pk, Route.pk, Route.route_id, Route.route_short_name, Route.route_long_name
        )
        .order_by(Route.route_id)
    ).all():
        routes_by_service.setdefault(service_pk, []).append(
            {
                "pk": route_pk,
                "route_id": route_id,
                # 画面に出す名前。**短縮名だけでは何線か分からないことがある**ので、
                # 長い名前を優先し、無ければ短縮名、無ければ ID を出す
                "name": long_name or short_name or route_id,
                "trip_count": int(trip_count),
            }
        )
        # 路線で絞って見るための選択肢（**期間に依らず同じ並び**）。
        # 日ごとの結果から作ると、表示中の 2 か月に走らない路線が選べなくなり、
        # 月を送るたびに選択肢が増減する
        entry = all_routes.setdefault(
            route_pk,
            {
                "pk": route_pk,
                "route_id": route_id,
                "name": long_name or short_name or route_id,
                "trip_count": 0,
            },
        )
        entry["trip_count"] = int(entry["trip_count"]) + int(trip_count)

    days: list[dict[str, Any]] = []
    current = from_date
    while current <= to_date:
        running: list[dict[str, Any]] = []
        routes: dict[int, dict[str, Any]] = {}

        for service in services:
            state = _service_state_on(
                current,
                calendar=calendars.get(service.pk),
                exception=exceptions.get(service.pk, {}).get(current),
            )
            if state is None:
                continue
            running.append({"pk": service.pk, "service_id": service.service_id, "state": state})
            for route in routes_by_service.get(service.pk, ()):
                existing = routes.get(route["pk"])
                if existing is None:
                    # **どの運行日で走る路線かを持たせる。** 路線で絞ったときに
                    # 「その日その路線を動かしている運行日」だけを出すために使う
                    routes[route["pk"]] = {**route, "service_pks": [service.pk]}
                else:
                    existing["trip_count"] += route["trip_count"]
                    existing["service_pks"].append(service.pk)

        days.append(
            {
                "date": format_date(current),
                "weekday": current.weekday(),
                "services": running,
                "routes": sorted(routes.values(), key=lambda item: str(item["route_id"])),
                "trip_count": sum(int(item["trip_count"]) for item in routes.values()),
            }
        )
        current += timedelta(days=1)

    return {
        "from": format_date(from_date),
        "to": format_date(to_date),
        "routes": sorted(all_routes.values(), key=lambda item: str(item["route_id"])),
        "services": [
            {
                "pk": service.pk,
                "service_id": service.service_id,
                "version": service.version,
            }
            for service in services
        ],
        "days": days,
    }


def _service_state_on(
    value: date, *, calendar: Calendar | None, exception: int | None
) -> str | None:
    """その日にこの運行日が動くか。動くなら理由を返す。

      - `"calendar"`: 曜日設定どおりに運行する
      - `"added"`: 例外（`exception_type=1`）で運行する
      - `None`: 運行しない（曜日設定に無い、または例外で運休）

    **例外の運休は曜日設定より強い**（GTFS 仕様）。
    """
    by_calendar = False
    if calendar is not None:
        flags = tuple(int(getattr(calendar, attr) or 0) for attr in WEEKDAY_ATTRS)
        within = True
        if calendar.start_date is not None and value < calendar.start_date:
            within = False
        if calendar.end_date is not None and value > calendar.end_date:
            within = False
        by_calendar = within and bool(flags) and flags[value.weekday()] == 1

    if exception == EXCEPTION_REMOVED:
        return None
    if exception == EXCEPTION_ADDED:
        return "added"
    return "calendar" if by_calendar else None


def _bump_row_counts(session: Session, dataset: Dataset, deltas: dict[str, int]) -> None:
    """行数キャッシュの差分更新（設計書 E-3）。"""
    counts = dict(dataset.row_counts or {})
    changed = False
    for table, delta in deltas.items():
        if delta == 0:
            continue
        counts[table] = max(0, int(counts.get(table, 0)) + delta)
        changed = True
    if changed:
        dataset.row_counts = counts
        session.flush()
