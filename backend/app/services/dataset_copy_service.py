"""Dataset の複製（設計書 E-11 / API 設計 5-6）。

**ダイヤ改正のたびに全部を打ち直させない。** 改正で変わるのは時刻と一部の便で
あり、事業者・停留所・路線はほとんど変わらない。前回の Dataset をひな形にできれば、
打ち直す量が桁で減る。

## 複製は 3 段階（累積）

    agency   事業者情報だけ（agency / feed_info / attributions / jp_agency_info）
    network  + 停留所・路線（stops / levels / pathways / routes / shapes / jp_*）
    all      + 便・時刻（services / calendar / trips / stop_times / 運賃 / 読み仮名）

**任意の組み合わせにしない。** `routes` は `agency` を、`trips` は `routes` と
`services` を要求する。飛び番の選択を許すと参照切れの Dataset を作れてしまう
ので、段階を累積にして構造上あり得なくする。

## pk の張り替えは SQL の JOIN で行う

行をアプリへ運んで辞書で対応づける実装にしない（`stop_times` は数万行になる /
要件36）。**GTFS ID が Dataset 内で一意である**ことを使えば、SQL の中で
「元の親 → 同じ GTFS ID を持つ新しい親」を引ける。

    INSERT INTO stop_times (dataset_id, trip_pk, stop_pk, ...)
    SELECT :new, nt.pk, ns.pk, ...
      FROM stop_times st
      JOIN trips ot ON ot.pk = st.trip_pk
      JOIN trips nt ON nt.dataset_id = :new AND nt.trip_id = ot.trip_id
      ...
     WHERE st.dataset_id = :old

文は登録簿（`TableInfo`）から組み立てる。22 テーブル分を手で書くと、列を 1 つ
足したときに複製だけが取り残される。

## 引き継がないもの

- **原本 ZIP**（`original_file_*`）。複製の原本は「取り込んだファイル」ではない。
  Tier D（原本 ZIP にしか無いファイル）は複製に含められないので、`dataset_files`
  も引き継がず、応答で明示する
- Validation の結果。データが同じでも、実行していないものを「済み」に見せない
- 監査ログ。複製は新しい行の作成であり、元の履歴を持ち込まない
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from app.errors import ConflictError, ValidationError
from app.gtfs.tables import TABLES, Reference, TableInfo, all_references
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.user import User
from app.services import audit_service, dataset_service

logger = get_logger(__name__)

CopyDepth = Literal["agency", "network", "all"]

# 段階ごとに含めるテーブル（累積）。**親を含まない段階を作らない。**
DEPTH_TABLES: dict[str, frozenset[str]] = {
    "agency": frozenset({"feed_info", "agency", "jp_agency_info", "attributions"}),
    "network": frozenset(
        {
            "levels",
            "stops",
            "pathways",
            "routes",
            "jp_route_info",
            "shapes",
            "shape_points",
            "jp_offices",
            "jp_patterns",
        }
    ),
    "all": frozenset(
        {
            "services",
            "calendar",
            "calendar_dates",
            "trips",
            "stop_times",
            "frequencies",
            "transfers",
            "fare_attributes",
            "fare_rules",
            "translations",
            "licenses",
        }
    ),
}

DEPTH_ORDER: tuple[CopyDepth, ...] = ("agency", "network", "all")

DEPTH_LABELS: dict[str, str] = {
    "agency": "事業者情報",
    "network": "停留所・路線",
    "all": "便・時刻",
}

# 複製で引き継がない列。**行の identity と履歴に属するもの**である。
SKIP_COLUMNS = frozenset({"pk", "dataset_id", "version", "created_at", "updated_at"})


def tables_for(depth: CopyDepth) -> tuple[str, ...]:
    """その段階で複製するテーブル（**親 → 子の順**）。

    順序は**登録簿の参照関係から作る**（トポロジカル順）。削除順
    （`gtfs_purge.GTFS_TABLES`）の逆にはしない — あちらは `shapes` を末尾で
    個別に消す作りで、順序の一覧としては完全ではない。参照を足したときに
    順序も自動で追従するほうが安全である。
    """
    included: set[str] = set()
    for level in DEPTH_ORDER:
        included |= DEPTH_TABLES[level]
        if level == depth:
            break

    ordered: list[str] = []
    remaining = set(included)
    while remaining:
        ready = sorted(
            name
            for name in remaining
            # 依存先（参照している親）が済んでいるものから出す。含まれない
            # テーブルへの参照は無視する（その段階では複製しないため）
            if not {reference.table for reference in all_references(TABLES[name])}
            & remaining - {name}
        )
        if not ready:  # 循環参照。登録簿の誤りなので気付けるようにする
            raise ValidationError(
                "複製の順序を決められません（参照が循環しています）。",
                details={"tables": sorted(remaining)},
            )
        ordered.extend(ready)
        remaining -= set(ready)
    return tuple(ordered)


def copy_dataset(
    session: Session,
    *,
    source: Dataset,
    name: str,
    description: str | None,
    depth: CopyDepth,
    actor: User,
) -> tuple[Dataset, dict[str, int]]:
    """`source` をひな形に新しい Dataset を作る。戻り値は (新 Dataset, 複製件数)。"""
    if source.status == "importing":
        raise ConflictError(
            "取り込み処理中の Dataset は複製できません。完了を待ってください。",
            code="DATASET_BUSY",
            details={"status": source.status},
        )
    if depth not in DEPTH_TABLES:
        raise ValidationError(
            "depth は agency / network / all のいずれかです。",
            details={"field": "depth", "value": depth},
        )

    target = dataset_service.create_dataset(
        session,
        project_id=source.project_id,
        name=name,
        description=description,
        actor=actor,
    )
    # 版・プロファイル・出力する版は引き継ぐ（同じ事業者の次の改正だから）。
    # **原本 ZIP と Validation の結果は引き継がない**（モジュールの注記）
    target.gtfs_jp_version = source.gtfs_jp_version
    target.validation_profile = source.validation_profile
    target.export_target_spec = source.export_target_spec
    target.fare_attributes_exempt = source.fare_attributes_exempt
    target.source_type = "copy"
    # **どこから来たデータかを Dataset 自身が答えられるようにする。**
    # 元を消しても複製は残る（FK は SET NULL）
    target.copied_from_dataset_id = source.id
    session.flush()

    _guard_ambiguous_keys(session, source.id, depth)

    counts: dict[str, int] = {}
    for table in tables_for(depth):
        copied = _copy_table(session, TABLES[table], source.id, target.id, actor)
        if copied:
            counts[table] = copied

    target.row_counts = dict(counts)
    session.flush()

    audit_service.record(
        session,
        action="CREATE",
        actor=actor,
        dataset=target,
        entity_type="datasets",
        entity_id=target.id,
        summary=(
            f"Dataset を複製（元: {source.name} / 範囲: {DEPTH_LABELS[depth]}まで / "
            f"{sum(counts.values())} 行）"
        ),
        after={"source_dataset_id": source.id, "depth": depth, "row_counts": counts},
    )

    logger.info(
        "dataset copied",
        extra={
            "extra_fields": {
                "source_dataset_id": source.id,
                "dataset_id": target.id,
                "depth": depth,
                "rows": sum(counts.values()),
            }
        },
    )
    return target, counts


# -----------------------------------------------------------------------------
# 1 テーブル分の INSERT ... SELECT を組み立てる
# -----------------------------------------------------------------------------
def _copy_table(
    session: Session, info: TableInfo, source_id: int, target_id: int, actor: User
) -> int:
    columns = _copyable_columns(info)
    references = {
        reference.attr: reference for reference in all_references(info) if reference.attr in columns
    }

    # **`stop_times` と `shape_points` は `dataset_id` を持たない**（設計書 D-10。
    # 行数が桁違いなので共通列を置かない）。この 2 つは親を辿って絞り込む。
    has_dataset_id = hasattr(info.model, "dataset_id")

    select_parts: list[str] = [str(target_id)] if has_dataset_id else []
    insert_parts: list[str] = ["dataset_id"] if has_dataset_id else []
    joins: list[str] = []
    conditions: list[str] = []
    # 親側（元 Dataset）の別名。`dataset_id` を持たない表の絞り込みに使う
    parent_alias: str | None = None
    # 自分自身への参照（`stops.parent_station`）。INSERT では入れられない
    self_references: list[Reference] = []

    for index, (attr, reference) in enumerate(references.items()):
        target_info = TABLES[reference.table]
        key = target_info.gtfs_id_attr
        if key is None:  # 登録簿の不整合。ここで気付けるようにする
            raise ValidationError(
                f"{reference.table} に GTFS ID の列がないため複製できません。",
                details={"table": info.name, "column": attr},
            )

        if reference.table == info.name:
            # **同じ文の中では自分が今入れている行を引けない。**
            # いったん NULL で入れ、挿入後に UPDATE で繋ぐ（`_link_self_reference`）
            self_references.append(reference)
            insert_parts.append(attr)
            select_parts.append("NULL")
            continue

        old, new = f"o{index}", f"n{index}"
        # LEFT JOIN にするのは、参照が任意の列や参照切れの行（`raw_*_id` に原本を
        # 残している行）を落とさないため
        joins.append(
            f"LEFT JOIN {target_info.name} {old} ON {old}.pk = s.{attr} "
            f"LEFT JOIN {target_info.name} {new} "
            f"ON {new}.dataset_id = {target_id} "
            f"AND coalesce({new}.{key}, '') = coalesce({old}.{key}, '')"
        )
        # **参照先を失う行は複製しない。** 段階を絞ったとき（`agency` だけ複製して
        # `trips` を含めない等）、便を指す attributions を「便の指定なし」に化けさせて
        # コピーすると、フィード全体に効く権利表記に意味が変わってしまう。
        # 落とすなら黙って落とさず、件数に出す（応答の `copied_rows`）
        conditions.append(f"(s.{attr} IS NULL OR {new}.pk IS NOT NULL)")

        if attr == info.parent_attr:
            parent_alias = old
        insert_parts.append(attr)
        select_parts.append(f"{new}.pk")

    for column in columns:
        if column in references:
            continue
        insert_parts.append(column)
        if column in ("created_by", "updated_by"):
            select_parts.append(str(actor.id))
        else:
            select_parts.append(f"s.{column}")

    if has_dataset_id:
        conditions.insert(0, "s.dataset_id = :source")
    elif parent_alias is not None:
        conditions.insert(0, f"{parent_alias}.dataset_id = :source")
    else:  # 登録簿の不整合（親も dataset_id も無い表は絞り込めない）
        raise ValidationError(
            f"{info.name} は複製の対象を特定できません。", details={"table": info.name}
        )

    statement = text(
        f"INSERT INTO {info.name} ({', '.join(insert_parts)}) "  # noqa: S608 - 列名は登録簿由来
        f"SELECT {', '.join(select_parts)} "
        f"FROM {info.name} s {' '.join(joins)} "
        f"WHERE {' AND '.join(conditions)}"
    )
    result = session.execute(statement, {"source": source_id})
    # `rowcount` は CursorResult にしか無い（mypy には見えない）
    copied = int(getattr(result, "rowcount", 0) or 0)

    for reference in self_references:
        _link_self_reference(session, info, reference, source_id, target_id)

    return copied


def _link_self_reference(
    session: Session, info: TableInfo, reference: Reference, source_id: int, target_id: int
) -> None:
    """自分自身への参照を、複製した行どうしで繋ぎ直す。

    `stops.parent_station` がこれに当たる。**INSERT ... SELECT では引けない**
    （まだ入れていない行を参照することになる）ので、入れ終わってから
    「元の親と同じ GTFS ID を持つ新しい行」へ向ける。

    繋がなければ親子 2 階層が失われる（標柱がどの停留所のものか分からなくなる）。
    """
    key = info.gtfs_id_attr
    if key is None:
        return

    session.execute(
        text(
            f"UPDATE {info.name} n SET {reference.attr} = np.pk "  # noqa: S608 - 登録簿由来
            f"FROM {info.name} o "
            f"JOIN {info.name} op ON op.pk = o.{reference.attr} "
            f"JOIN {info.name} np ON np.dataset_id = :target AND np.{key} = op.{key} "
            f"WHERE n.dataset_id = :target AND o.dataset_id = :source AND n.{key} = o.{key}"
        ),
        {"source": source_id, "target": target_id},
    )


def _copyable_columns(info: TableInfo) -> tuple[str, ...]:
    """複製する列。**生成列を外す**のが要点である。

    `stops.geom` は緯度経度からの生成列（設計書 D-5）なので、INSERT に含めると
    DB が拒否する。逆に `shapes.geom` は表示用のキャッシュ（普通の列）なので
    引き継ぐ — 引き継がないと地図が空になる。
    """
    mapper = inspect(info.model)
    names: list[str] = []
    for column in mapper.columns:
        if column.key in SKIP_COLUMNS:
            continue
        if column.computed is not None:
            continue
        names.append(column.key)
    return tuple(names)


def _guard_ambiguous_keys(session: Session, source_id: int, depth: CopyDepth) -> None:
    """**GTFS ID が空の行が複数ある表を検出する。**

    pk の張り替えは GTFS ID の一致で行うので、ID が空の行が 2 つ以上あると
    どちらへ繋ぐか決まらない。GTFS が `agency_id` の省略を許すのは事業者が
    1 つのときだけなので、正常なデータでは起こらない。**黙って間違った親へ
    繋ぐより、複製を断る。**
    """
    included = set(tables_for(depth))
    for name in included:
        info = TABLES[name]
        key = info.gtfs_id_attr
        if key is None:
            continue
        if not hasattr(info.model, "dataset_id"):
            continue
        column = getattr(info.model, key)
        blank = session.scalar(
            select(func.count())
            .select_from(info.model)
            .where(info.model.dataset_id == source_id, column.is_(None))
        )
        if (blank or 0) > 1:
            raise ValidationError(
                f"{info.name} に {key} が空の行が {blank} 件あるため複製できません。"
                "先に ID を入れてください。",
                details={"table": info.name, "column": key, "blank_rows": blank},
            )


__all__ = ["DEPTH_LABELS", "DEPTH_ORDER", "CopyDepth", "copy_dataset", "tables_for"]
