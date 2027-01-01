"""被参照の集計と削除の連鎖（API 設計 1-8 / 要件16）。

**削除方針は DB の FK 定義（`ondelete`）から導く。** 登録簿へ書き写すと、
DB と方針がずれたときにアプリだけが正しいつもりで動く。真実は 1 つにする。

| `ondelete` | 意味 | 削除時の扱い |
|---|---|---|
| `CASCADE` | 親に従属する子（`stop_times.trip_pk` 等） | 親を消せば DB が消す。件数は必ず提示する |
| `SET NULL` | 任意のリンク（`stops.level_pk` 等） | 参照を外す（行は残る） |
| `RESTRICT` | 独立したデータからの参照 | 既定は削除を拒否。`cascade` で名指しされた場合のみ消す |

`RESTRICT` を既定で拒否するのが要件16 の要である。「関連データを黙って
消さない」ためには、**DB が拒否する設計**にしておき、アプリが明示的な
指示を受けたときだけ順序を守って消す。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.gtfs.tables import TABLES, Reference, TableInfo


@dataclass(frozen=True, slots=True)
class IncomingReference:
    """「このテーブルの行を指している」参照。"""

    # 参照している側のテーブル名
    table: str
    # 参照している側の列（モデル属性）
    attr: str
    # spec 上の列名（利用者向けの表示に使う）
    field: str
    # CASCADE / SET NULL / RESTRICT
    on_delete: str

    @property
    def mode(self) -> str:
        """削除時の扱い。"""
        match self.on_delete:
            case "CASCADE":
                return "cascade"
            case "SET NULL":
                return "detach"
            case _:
                return "block"


def _on_delete_of(model: type[Any], attr: str) -> str:
    """モデル属性の FK の `ondelete` を読む。"""
    attribute = getattr(model, attr, None)
    if not isinstance(attribute, InstrumentedAttribute):
        return "RESTRICT"

    for column in attribute.property.columns:
        for foreign_key in column.foreign_keys:
            return (foreign_key.ondelete or "NO ACTION").upper()
    return "RESTRICT"


def incoming_references(target: str) -> list[IncomingReference]:
    """`target` テーブルを指している参照の一覧。

    登録簿（前向きの参照）から逆引きして作る。参照の定義を 2 度書かない。
    """
    found: list[IncomingReference] = []

    for info in TABLES.values():
        for reference in info.references:
            if reference.table != target:
                continue
            found.append(
                IncomingReference(
                    table=info.name,
                    attr=reference.attr,
                    field=reference.field,
                    on_delete=_on_delete_of(info.model, reference.attr),
                )
            )

    # 親子関係（dataset_id を持たない従属テーブル）も参照として扱う。
    # `calendar` / `calendar_dates` / `stop_times` / `shape_points` は
    # 登録簿の `references` ではなく `parent_attr` で親を指している。
    for info in TABLES.values():
        if info.parent_table != target or info.parent_attr is None:
            continue
        found.append(
            IncomingReference(
                table=info.name,
                attr=info.parent_attr,
                field=info.parent_attr,
                on_delete=_on_delete_of(info.model, info.parent_attr),
            )
        )

    return found


@dataclass(frozen=True, slots=True)
class ReferenceCount:
    reference: IncomingReference
    count: int
    cascade_allowed: bool

    def to_dict(self) -> dict[str, Any]:
        target = TABLES.get(self.reference.table)
        return {
            "table": self.reference.table,
            "label": target.resource if target else self.reference.table,
            "column": self.reference.field,
            "count": self.count,
            "mode": self.reference.mode,
            "cascade_allowed": self.cascade_allowed,
        }


def _cascade_allowed(reference: IncomingReference, source_table: str) -> bool:
    """このテーブルを cascade で消してよいか。

    `stop_times` を Stop 単位の cascade で消させないのは、便の停車列から
    1 停留所だけ抜けると**時刻表としての意味が壊れる**ためである
    （API 設計 1-8）。Trip を消すか Stop を残すかの判断を利用者に求める。
    """
    return not (reference.table == "stop_times" and source_table == "stops")


def count_references(
    session: Session,
    info: TableInfo,
    pk: int,
) -> list[ReferenceCount]:
    """この行を指している件数をテーブルごとに数える。"""
    results: list[ReferenceCount] = []

    for reference in incoming_references(info.name):
        target = TABLES.get(reference.table)
        if target is None:
            continue

        attribute = getattr(target.model, reference.attr, None)
        if not isinstance(attribute, InstrumentedAttribute):
            continue

        count = (
            session.scalar(select(func.count()).select_from(target.model).where(attribute == pk))
            or 0
        )
        results.append(
            ReferenceCount(
                reference=reference,
                count=int(count),
                cascade_allowed=_cascade_allowed(reference, info.name),
            )
        )

    # 件数の多い順。作業の判断材料として重要なものを先に見せる
    results.sort(key=lambda item: (-item.count, item.reference.table))
    return results


def blocking_references(counts: list[ReferenceCount], cascade: set[str]) -> list[ReferenceCount]:
    """削除を妨げている参照。

    `mode == "block"`（FK が RESTRICT）で件数があり、かつ `cascade` に
    名指しされていないものが残っていれば削除できない。
    """
    blocking: list[ReferenceCount] = []
    for item in counts:
        if item.count == 0 or item.reference.mode != "block":
            continue
        if item.reference.table in cascade and item.cascade_allowed:
            continue
        blocking.append(item)
    return blocking


def apply_cascade(
    session: Session,
    info: TableInfo,
    pk: int,
    counts: list[ReferenceCount],
    cascade: set[str],
) -> dict[str, int]:
    """`cascade` で名指しされた参照を解消する。戻り値は table → 件数。

    削除順は**子から親**。`RESTRICT` を張っているので順序を間違えれば
    DB が拒否する — それが意図した安全網である（要件16）。
    """
    applied: dict[str, int] = {}

    for item in counts:
        reference = item.reference
        if item.count == 0:
            continue

        target = TABLES.get(reference.table)
        if target is None:
            continue

        attribute = getattr(target.model, reference.attr, None)
        if not isinstance(attribute, InstrumentedAttribute):
            continue

        if reference.mode == "detach":
            # 参照を外すだけ。行は残るため、削除件数（row_counts）には含めない。
            session.execute(
                update(target.model).where(attribute == pk).values({reference.attr: None})
            )
            continue

        if reference.mode == "block" and reference.table in cascade and item.cascade_allowed:
            # 子側をさらに辿る（例: routes → trips → stop_times）
            child_pks = list(
                session.scalars(
                    select(getattr(target.model, target.pk_attr)).where(attribute == pk)
                ).all()
            )
            for child_pk in child_pks:
                child_counts = count_references(session, target, int(child_pk))
                nested = apply_cascade(session, target, int(child_pk), child_counts, cascade)
                for table_name, count in nested.items():
                    applied[table_name] = applied.get(table_name, 0) + count

            session.execute(target.model.__table__.delete().where(attribute == pk))
            applied[reference.table] = applied.get(reference.table, 0) + item.count

        # mode == "cascade" は DB が消すのでここでは何もしない。
        # 件数は呼び出し側が cascade_deleted_counts で数える。

    session.flush()
    return applied


def cascade_deleted_counts(
    session: Session,
    info: TableInfo,
    pk: int,
    counts: list[ReferenceCount],
    *,
    _seen: set[tuple[str, int]] | None = None,
) -> dict[str, int]:
    """DB の CASCADE で自動的に消える件数（Audit と row_counts 用）。

    直接の子だけでなく、子孫テーブルまで再帰的に集計する。
    """
    seen = _seen if _seen is not None else set()
    result: dict[str, int] = {}
    for item in counts:
        reference = item.reference
        if reference.mode != "cascade" or item.count <= 0:
            continue
        table_name = reference.table
        result[table_name] = result.get(table_name, 0) + item.count

        target = TABLES.get(table_name)
        if target is None:
            continue
        attribute = getattr(target.model, reference.attr, None)
        if not isinstance(attribute, InstrumentedAttribute):
            continue
        child_pks = list(
            session.scalars(
                select(getattr(target.model, target.pk_attr)).where(attribute == pk)
            ).all()
        )
        for child_pk in child_pks:
            key = (table_name, int(child_pk))
            if key in seen:
                continue
            seen.add(key)
            child_counts = count_references(session, target, int(child_pk))
            nested = cascade_deleted_counts(
                session, target, int(child_pk), child_counts, _seen=seen
            )
            for nested_table, nested_count in nested.items():
                result[nested_table] = result.get(nested_table, 0) + nested_count
    return result


__all__ = [
    "IncomingReference",
    "Reference",
    "ReferenceCount",
    "apply_cascade",
    "blocking_references",
    "cascade_deleted_counts",
    "count_references",
    "incoming_references",
]
