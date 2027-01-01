"""Dataset の有効期間（feed_start_date / feed_end_date）を、データに追従させる。

有効期間は取り込み時に導出していたが、その後に feed_info / calendar /
calendar_dates を画面で編集しても Dataset 側は古いままだった。概要画面の
「有効期間」と、期限切れ警告メール（`feed_expiry_service`）の基準日がずれる。

ここで ORM の flush を監視し、3 テーブルのどれかに変更があった Dataset だけ
取り込み時と同じ規則で導出し直す。編集経路（表の行編集・運行日編集・祝日の
一括設定・feed_info への期間合わせ・差分適用など）ごとに呼び忘れる心配が無い。
取り込み（COPY）は ORM を通らないので、importer が同じ関数を直接呼ぶ。
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import event, text
from sqlalchemy.orm import Session

_PENDING_KEY = "feed_period_dataset_ids"

_PERIOD_SQL = text(
    """
    SELECT
        (SELECT min(feed_start_date) FROM feed_info WHERE dataset_id = :ds),
        (SELECT max(feed_end_date) FROM feed_info WHERE dataset_id = :ds),
        (SELECT min(start_date) FROM calendar WHERE dataset_id = :ds),
        (SELECT max(end_date) FROM calendar WHERE dataset_id = :ds),
        (SELECT min(date) FROM calendar_dates WHERE dataset_id = :ds),
        (SELECT max(date) FROM calendar_dates WHERE dataset_id = :ds)
    """
)


def derive_feed_period(session: Session, dataset_id: int) -> tuple[date | None, date | None]:
    """feed_info の値を優先し、無ければ calendar と calendar_dates の最小・最大。"""
    feed_start, feed_end, cal_start, cal_end, date_min, date_max = session.execute(
        _PERIOD_SQL, {"ds": dataset_id}
    ).one()
    starts = [value for value in (feed_start, cal_start, date_min) if value is not None]
    ends = [value for value in (feed_end, cal_end, date_max) if value is not None]
    return (
        feed_start or (min(starts) if starts else None),
        feed_end or (max(ends) if ends else None),
    )


def _period_tables() -> tuple[type, ...]:
    from app.models.gtfs.core import Calendar, CalendarDate
    from app.models.gtfs.optional import FeedInfo

    return (FeedInfo, Calendar, CalendarDate)


@event.listens_for(Session, "before_flush")
def _collect_changed_datasets(session: Session, flush_context: object, instances: object) -> None:
    tables = _period_tables()
    changed: set[int] = set()
    for obj in (*session.new, *session.dirty, *session.deleted):
        dataset_id = getattr(obj, "dataset_id", None) if isinstance(obj, tables) else None
        if isinstance(dataset_id, int):
            changed.add(dataset_id)
    if changed:
        session.info.setdefault(_PENDING_KEY, set()).update(changed)


@event.listens_for(Session, "after_flush_postexec")
def _refresh_feed_period(session: Session, flush_context: object) -> None:
    dataset_ids = session.info.pop(_PENDING_KEY, None)
    if not dataset_ids:
        return

    from app.models.dataset import Dataset

    for dataset_id in dataset_ids:
        dataset = session.get(Dataset, dataset_id)
        if dataset is None:
            continue
        start, end = derive_feed_period(session, dataset_id)
        # 値が変わったときだけ代入する（Dataset の楽観ロックの版を無用に進めない）
        if dataset.feed_start_date != start:
            dataset.feed_start_date = start
        if dataset.feed_end_date != end:
            dataset.feed_end_date = end
