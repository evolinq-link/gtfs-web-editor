"""Dataset 配下の GTFS データを消す（設計書 D-1 / 要件16）。

**依存の順序をここ 1 箇所に持つ。** 再取り込み（`replace=true`）と Dataset の
削除の両方が同じ順序を必要とするため、Service ごとに順序を書き写すと片方だけ
直して壊れる。

`datasets` からの `ON DELETE CASCADE` に任せられない理由:

  兄弟テーブル間の FK（`stop_times.stop_pk → stops.pk`）が `RESTRICT` で、
  これは**文の途中で即座に**検査される。`datasets` の 1 行を消すと
  PostgreSQL は `stops` と `stop_times` の両方へ CASCADE を波及させるが、
  `stops` の行を消す時点で `stop_times` がまだ残っていれば RESTRICT に当たる。
  同じ文の中で両方消えるのに失敗するのはこのためである。
  **子から親の順に、明示的に消す**のが正しい（要件16 の保護は単体削除の
  ためのものであり、Dataset ごとの一括削除を諦める理由にはならない）。
"""

from __future__ import annotations

from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.models.dataset import DatasetFile

# 子から親の順。`shapes` は `shape_points` の後（末尾で個別に消す）。
GTFS_TABLES: tuple[str, ...] = (
    "stop_times",
    "shape_points",
    "frequencies",
    "transfers",
    "fare_rules",
    "fare_attributes",
    "attributions",
    "licenses",
    "translations",
    "trips",
    "jp_patterns",
    "jp_offices",
    "calendar_dates",
    "calendar",
    "services",
    "jp_route_info",
    "routes",
    "pathways",
    "stops",
    "levels",
    "jp_agency_info",
    "agency",
    "feed_info",
)


def clear_gtfs_data(session: Session, dataset_id: int) -> None:
    """既存の GTFS データを消す（再取り込み / Dataset 削除の前処理）。

    子から親の順に消す。`ON DELETE RESTRICT` を張っているため、順序を
    間違えると DB が拒否する — それが意図した挙動である（要件16）。

    Dataset 自体（名前・設定・監査ログの参照）はここでは消さない。
    """
    for table in GTFS_TABLES:
        if table == "stop_times":
            # dataset_id を持たない子テーブルは親を辿って消す
            session.execute(
                text(
                    "DELETE FROM stop_times WHERE trip_pk IN "
                    "(SELECT pk FROM trips WHERE dataset_id = :ds)"
                ),
                {"ds": dataset_id},
            )
        elif table == "shape_points":
            session.execute(
                text(
                    "DELETE FROM shape_points WHERE shape_pk IN "
                    "(SELECT pk FROM shapes WHERE dataset_id = :ds)"
                ),
                {"ds": dataset_id},
            )
        else:
            session.execute(
                text(f"DELETE FROM {table} WHERE dataset_id = :ds"),  # noqa: S608
                {"ds": dataset_id},
            )

    # shapes は shape_points の後に消す
    session.execute(text("DELETE FROM shapes WHERE dataset_id = :ds"), {"ds": dataset_id})

    session.execute(delete(DatasetFile).where(DatasetFile.dataset_id == dataset_id))
    session.flush()


__all__ = ["GTFS_TABLES", "clear_gtfs_data"]
