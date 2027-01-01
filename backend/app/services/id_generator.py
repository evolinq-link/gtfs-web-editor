"""GTFS ID の採番（設計書 H-5 / 要件17）。

**独立した Service にしている理由**は、採番規則が事業者ごとに違うためである。
「`_copy` を付ける」以外に「日付を付ける」「連番をゼロ埋めする」といった
規則が実務で使われる。規則を差し替えられる形にしておき、どの規則で採番したかを
API と監査ログに返す（利用者が後から追えるようにする）。

現時点の規則は 1 つ（`suffix_copy`）。増やすときはここへ関数を足し、
呼び出し側は `rule` 名で選ぶ。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.errors import ConflictError
from app.gtfs.tables import TableInfo

# 衝突回避の試行上限。これを超えるのは規則側の問題なので黙って続けない
MAX_ATTEMPTS = 100

RULE_SUFFIX_COPY = "suffix_copy"


@dataclass(frozen=True, slots=True)
class GeneratedId:
    value: str
    rule: str
    attempts: int


def _exists(session: Session, info: TableInfo, dataset_id: int, value: str) -> bool:
    attribute = getattr(info.model, info.gtfs_id_attr or "", None)
    if not isinstance(attribute, InstrumentedAttribute):
        return False
    count = (
        session.scalar(
            select(func.count())
            .select_from(info.model)
            .where(info.model.dataset_id == dataset_id, attribute == value)
        )
        or 0
    )
    return count > 0


def next_copy_id(
    session: Session,
    info: TableInfo,
    dataset_id: int,
    original: str,
    *,
    suffix: str = "_copy",
) -> GeneratedId:
    """`{orig}_copy` → 衝突時 `_copy_2`, `_copy_3` …（設計書 H-5）。

    最終的な一意性は DB の UNIQUE 制約が担保する。ここでの確認は
    「利用者に分かりやすい ID を選ぶ」ためであり、競合時の最後の砦ではない。
    """
    candidate = f"{original}{suffix}"
    attempts = 1

    while _exists(session, info, dataset_id, candidate):
        attempts += 1
        if attempts > MAX_ATTEMPTS:
            raise ConflictError(
                f"ID を採番できませんでした（{MAX_ATTEMPTS} 回試行）。"
                "ID を明示して指定してください。",
                code="DUPLICATE_GTFS_ID",
                details={"original": original, "attempts": attempts},
            )
        candidate = f"{original}{suffix}_{attempts}"

    return GeneratedId(value=candidate, rule=RULE_SUFFIX_COPY, attempts=attempts)


__all__ = ["MAX_ATTEMPTS", "RULE_SUFFIX_COPY", "GeneratedId", "next_copy_id"]
