"""GTFS テーブルの編集（API 設計 6-1 / 1-7 / 1-8）。

Router から見た入口は 4 つ。

    create_row / update_row / delete_row / references_of

**この 4 つを 19 テーブルで共用する。** テーブルごとに書くと、楽観ロックの
確認や Audit の記録が抜けた実装が必ず混入する。

守っている規則:

  1. **更新・削除は `version` を必須にする**（設計書 D-1 原則5 / API 設計 1-7）
  2. **参照されている行を黙って消さない**（要件16 / API 設計 1-8）
  3. **すべての書き込みを `audit_logs` に残す**（要件26 / 38）
  4. GTFS ID の重複は 409 で返す（要件7）
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.errors import AppError, ConflictError, ValidationError
from app.gtfs.field_input import resolve_input
from app.gtfs.gtfs_time import format_time
from app.gtfs.spec.types import FileSpec
from app.gtfs.tables import TABLES, TableInfo
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.user import User
from app.repositories import gtfs_repository, references
from app.services import (
    audit_service,
    dataset_service,
    gtfs_read_service,
    id_suggest_service,
    stop_time_order,
)

logger = get_logger(__name__)

# この件数を超える cascade 削除は Job にする（API 設計 1-8）
CASCADE_SYNC_LIMIT = 10_000


def _require_editable(dataset: Dataset, info: TableInfo) -> None:
    """編集してよい状態か。

    状態判定は `dataset_service.ensure_editable` に統一し、ここでは表固有の
    編集可否だけを見る。
    """
    dataset_service.ensure_editable(dataset)
    if not info.row_editable:
        # **派生データと矛盾する書き換えを塞ぐ。** `shape_points` を 1 行
        # 直しても `shapes.geom` は追従せず、地図が古い線を描いたままになる
        # （`geom_stale` も立たない）。点列は Shape Editor が扱い、
        # そこでは保存のたびに geom / 簡略化 / 全長を作り直す。
        raise ConflictError(
            f"{info.name} は表から直接編集できません。"
            "形状の点列は Shape Editor（形状を編集）から変更してください。",
            code="USE_SHAPE_EDITOR" if info.name == "shape_points" else "TABLE_NOT_ROW_EDITABLE",
            details={"table": info.name, "use": "PUT /api/datasets/{ds}/shapes/{pk}/points"},
        )


def _version_of(row: Any, info: TableInfo) -> int | None:
    if not info.has_version:
        return None
    version = getattr(row, "version", None)
    return int(version) if isinstance(version, int) else None


def _check_version(
    row: Any,
    info: TableInfo,
    expected: int | None,
    serialized: dict[str, Any],
    *,
    parent: Any | None = None,
) -> Any | None:
    """楽観ロック（API 設計 1-7）。

    409 に**現在のリソース全体**を載せる。フロントが再取得なしで
    「誰が何を変えたか」を差分表示できるようにするため。

    `stop_times` は親 Trip の version で守り、**version を必須**にする。
    成功時に親の version を呼び出し側が 1 回進める。
    戻り値はロックした親行（`stop_times` 以外は None）。
    """
    if info.name == "stop_times":
        return _check_stop_time_parent_version(row, info, expected, serialized, parent)
    if not info.has_version:
        # 従来の従属テーブル（calendar 等）は親の version があれば照合する
        _check_parent_version(row, info, expected, serialized)
        return None

    if expected is None:
        raise ValidationError(
            "version を指定してください。",
            details={"field": "version"},
        )

    current = _version_of(row, info)
    if current != expected:
        raise ConflictError(
            "この行は他の利用者によって更新されています。最新の内容を確認してください。",
            code="VERSION_CONFLICT",
            details={
                "expected_version": expected,
                "current_version": current,
                "current": serialized,
            },
        )
    return None


def _lock_parent_for_update(session: Session, info: TableInfo, parent_pk: Any) -> Any | None:
    """親行を `FOR UPDATE` で取得する（同時変更を直列化する）。"""
    if info.parent_attr is None or info.parent_table is None or parent_pk is None:
        return None
    parent_info = TABLES[info.parent_table]
    statement = select(parent_info.model).where(
        getattr(parent_info.model, parent_info.pk_attr) == parent_pk
    )
    if parent_info.has_version:
        statement = statement.with_for_update()
    return session.scalars(statement.execution_options(populate_existing=True)).first()


def _check_stop_time_parent_version(
    row: Any,
    info: TableInfo,
    expected: int | None,
    serialized: dict[str, Any],
    parent: Any | None,
) -> Any:
    """`stop_times` の更新・削除・追加を親 Trip の version で守る。

    version は必須。行を書く前に親をロックしているので、同時に来た 2 件の
    保存は直列化され、後から来た側は新しい version を見て 409 になる。
    """
    if expected is None:
        raise ValidationError(
            "version を指定してください。",
            details={"field": "version"},
        )
    if parent is None:
        from sqlalchemy.orm import object_session

        session = object_session(row)
        parent_pk = getattr(row, info.parent_attr, None) if info.parent_attr else None
        if session is not None and parent_pk is not None:
            parent = _lock_parent_for_update(session, info, parent_pk)

    current = getattr(parent, "version", None) if parent is not None else None
    if current != expected:
        parent_info = TABLES[info.parent_table] if info.parent_table else info
        parent_pk = getattr(row, info.parent_attr, None) if info.parent_attr else None
        raise ConflictError(
            f"親の {parent_info.name} が他の利用者によって更新されています。",
            code="VERSION_CONFLICT",
            details={
                "expected_version": expected,
                "current_version": current,
                "parent_table": parent_info.name,
                "parent_pk": parent_pk,
                "current": serialized,
            },
        )
    return parent


def _bump_parent_version(parent: Any | None, actor: User | None) -> None:
    """親 Trip の version を 1 回進める（updated_by も更新）。"""
    if parent is None or not hasattr(parent, "version"):
        return
    parent.version += 1
    if actor is not None and hasattr(parent, "updated_by"):
        parent.updated_by = actor.id


def _check_parent_version(
    row: Any, info: TableInfo, expected: int | None, serialized: dict[str, Any]
) -> None:
    """従属テーブルの楽観ロック。親の version と照合する。

    `stop_times` は行数のため version 列を持たない（設計書 D-10）。無検査で
    更新させると同時編集が黙って上書きされるため、送られた `version` を
    **親（Trip 等）の version として**照合する。

    省略時に検査しないのは、表の 1 セルだけ直す用途で親を別途取得させたく
    ないためである。同時編集を気にする画面は送ればよい。
    """
    if expected is None or info.parent_attr is None or info.parent_table is None:
        return

    from sqlalchemy.orm import object_session

    from app.gtfs.tables import TABLES

    parent_info = TABLES[info.parent_table]
    parent_pk = getattr(row, info.parent_attr, None)
    session = object_session(row)
    if parent_pk is None or session is None:
        return

    parent_row = session.get(parent_info.model, parent_pk)
    current = getattr(parent_row, "version", None) if parent_row is not None else None

    if current != expected:
        raise ConflictError(
            f"親の {parent_info.name} が他の利用者によって更新されています。",
            code="VERSION_CONFLICT",
            details={
                "expected_version": expected,
                "current_version": current,
                "parent_table": parent_info.name,
                "parent_pk": parent_pk,
                "current": serialized,
            },
        )


def _duplicate_gtfs_id_error(info: TableInfo, value: Any) -> ConflictError:
    return ConflictError(
        f"{info.gtfs_id_attr} が重複しています: {value}",
        code="DUPLICATE_GTFS_ID",
        details={"table": info.name, "column": info.gtfs_id_attr, "value": value},
    )


def _ensure_unique_gtfs_id(
    session: Session,
    info: TableInfo,
    dataset_id: int,
    value: Any,
    *,
    exclude_pk: int | None = None,
) -> None:
    """Dataset 内の GTFS ID の一意性（要件7）。

    DB にも UNIQUE 制約があるが、先に確認して分かりやすいエラーにする。
    制約違反の例外メッセージをそのまま見せると原因が伝わらない。
    """
    if info.gtfs_id_attr is None or value is None:
        return

    attribute = getattr(info.model, info.gtfs_id_attr, None)
    if not isinstance(attribute, InstrumentedAttribute):
        return

    statement = select(func.count()).select_from(info.model).where(attribute == value)
    if hasattr(info.model, "dataset_id"):
        statement = statement.where(info.model.dataset_id == dataset_id)
    if exclude_pk is not None:
        statement = statement.where(getattr(info.model, info.pk_attr) != exclude_pk)

    if (session.scalar(statement) or 0) > 0:
        raise _duplicate_gtfs_id_error(info, value)


def _validate_reference_targets(
    session: Session,
    info: TableInfo,
    dataset_id: int,
    values: dict[str, Any],
) -> None:
    """参照先が**同じ Dataset に存在するか**を確かめる。

    DB の FK は Dataset をまたいだ参照を防げない（FK は pk しか見ない）。
    ここで確認しないと、別事業者の停留所を指す行を作れてしまう（要件5）。

    親テーブルへの暗黙の参照（`stop_times.trip_pk` / `jp_agency_info.agency_pk`）も
    含める。`dataset_id` を持たない従属テーブルでは**これが唯一の防波堤**である。
    """
    from app.gtfs.tables import TABLES, all_references

    for reference in all_references(info):
        if reference.attr not in values:
            continue
        target_pk = values[reference.attr]
        if target_pk is None:
            continue

        target = TABLES.get(reference.table)
        if target is None:
            continue

        statement = (
            select(func.count())
            .select_from(target.model)
            .where(getattr(target.model, target.pk_attr) == target_pk)
        )
        if hasattr(target.model, "dataset_id"):
            statement = statement.where(target.model.dataset_id == dataset_id)

        if (session.scalar(statement) or 0) == 0:
            raise ValidationError(
                f"{reference.field} の参照先が見つかりません（この Dataset 内にありません）。",
                details={
                    "field": f"{reference.field}_pk",
                    "value": target_pk,
                    "reference_table": reference.table,
                },
            )


def _link_jp_pattern(
    session: Session, info: TableInfo, dataset_id: int, values: dict[str, Any]
) -> None:
    """trips.jp_pattern_id を書いたら、マスタ（jp_patterns）との紐付けを付け直す。

    jp_pattern_id は文字列が正で、マスタが無いのが第4.0版の正常な状態である
    （`tables.py` の trips の注記）。マスタがあれば（第3版以前のデータ）その行を
    指し、無ければ紐付けを外す。古い紐付けを残すと別のパターンを指したままになる。
    """
    if info.name != "trips" or "jp_pattern_id" not in values:
        return
    from app.models.gtfs.jp import JpPattern

    pattern_id = values["jp_pattern_id"]
    values["jp_pattern_pk"] = (
        None
        if pattern_id is None
        else session.scalar(
            select(JpPattern.pk).where(
                JpPattern.dataset_id == dataset_id, JpPattern.jp_pattern_id == pattern_id
            )
        )
    )


def _clear_raw_reference(info: TableInfo, values: dict[str, Any], row: Any) -> None:
    """参照を解決したら未解決値の退避列を消す（設計書 D-1 原則2）。

    `raw_route_id` を残したままにすると「参照が壊れている」という表示が
    直したあとも消えない。
    """
    for reference in info.references:
        if (
            reference.attr in values
            and values[reference.attr] is not None
            and reference.raw_attr
            and hasattr(row, reference.raw_attr)
        ):
            setattr(row, reference.raw_attr, None)


def _gtfs_id_of(info: TableInfo, row: Any) -> str | None:
    """この行の GTFS ID（無いテーブルでは None）。"""
    if info.gtfs_id_attr is None:
        return None
    value = getattr(row, info.gtfs_id_attr, None)
    return str(value) if value not in (None, "") else None


def _summarize(info: TableInfo, row: Any) -> str:
    gtfs_id = _gtfs_id_of(info, row)
    label = getattr(row, info.display_attr, None) if info.display_attr else None
    parts = [str(item) for item in (gtfs_id, label) if item]
    return f"{info.name}: {' / '.join(parts) if parts else f'pk={getattr(row, info.pk_attr)}'}"


def _audit_snapshot(info: TableInfo, serialized: dict[str, Any]) -> dict[str, Any]:
    """Audit へ残す値。**大きい項目は落とす。**

    `extra_fields` と `readings` は行ごとに大きくなりうる。監査ログは
    件数が多くなるため、差分の判断に必要な列だけを残す。
    """
    skip = {"readings", "created_at", "updated_at"}
    return {key: value for key, value in serialized.items() if key not in skip}


# =============================================================================
def references_of(
    session: Session,
    dataset: Dataset,
    table: str,
    pk: int,
) -> dict[str, Any]:
    """被参照の集計（API 設計 1-8）。削除ダイアログがこれを見て出す。"""
    info, _ = gtfs_read_service.resolve_table(dataset, table)
    gtfs_read_service.get_model_row(session, dataset, table, pk)

    counts = references.count_references(session, info, pk, include_downstream=True)
    blocking = references.blocking_references(counts, set())

    return {
        "deletable": len(blocking) == 0,
        "total": sum(item.count for item in counts),
        "references": [item.to_dict() for item in counts],
    }


def create_row(
    session: Session,
    dataset: Dataset,
    table: str,
    payload: dict[str, Any],
    *,
    actor: User | None = None,
) -> dict[str, Any]:
    """行を作る。"""
    info, resolver = gtfs_read_service.resolve_table(dataset, table)
    _require_editable(dataset, info)
    # **入力の検査より先に見る。** 「必須列が足りません」より「1 件しか持てません」
    # のほうが直接の原因であり、利用者は次に何をすべきか（既存の行を編集する）が分かる
    _check_single_row(session, info, dataset.id)

    values = resolve_input(info, resolver.file_spec, payload, partial=False)
    _apply_create_defaults(session, dataset.id, info, values)
    _link_jp_pattern(session, info, dataset.id, values)
    _validate_reference_targets(session, info, dataset.id, values)
    _validate_new_stop_time_sequence(session, info, values)
    _check_row_integrity(info, info.model(), values)
    _validate_stop_parent(session, dataset.id, info, None, values)
    _check_single_child(session, info, values)

    # `stop_times` の追加も親 Trip の version 必須。追加と version 前進を
    # 同じトランザクションに置かないと、同時追加で片方の変更が見えなくなる
    parent: Any | None = None
    if info.name == "stop_times":
        expected = payload.get("version")
        if not isinstance(expected, int) or isinstance(expected, bool):
            raise ValidationError("version を指定してください。", details={"field": "version"})
        parent_pk = values.get(info.parent_attr) if info.parent_attr else None
        parent = _lock_parent_for_update(session, info, parent_pk)
        current = getattr(parent, "version", None) if parent is not None else None
        if current != expected:
            raise ConflictError(
                "親の trips が他の利用者によって更新されています。",
                code="VERSION_CONFLICT",
                details={
                    "expected_version": expected,
                    "current_version": current,
                    "parent_table": info.parent_table,
                    "parent_pk": parent_pk,
                },
            )

    # 新規 stop_time は末尾に追加されるため、直前の停車の出発時刻より前の
    # 到着時刻を保存すると便内の時刻が逆行する。保存前に拒否する。
    if info.name == "stop_times":
        trip_pk = values.get("trip_pk")
        sequence = values.get("stop_sequence")
        if isinstance(trip_pk, int) and isinstance(sequence, int):
            stop_time_order.check_against_neighbors(
                session,
                trip_pk=trip_pk,
                sequence=sequence,
                arrival=values.get("arrival_time"),
                departure=values.get("departure_time"),
                field_arrival=(
                    "arrival_time" if values.get("arrival_time") is not None else "departure_time"
                ),
                field_departure=(
                    "departure_time" if values.get("departure_time") is not None else "arrival_time"
                ),
            )

    if info.gtfs_id_attr and info.gtfs_id_attr in values:
        _ensure_unique_gtfs_id(session, info, dataset.id, values[info.gtfs_id_attr])

    row = info.model()
    for attr, value in values.items():
        setattr(row, attr, value)
    if hasattr(row, "dataset_id"):
        row.dataset_id = dataset.id
    if hasattr(row, "created_by") and actor is not None:
        row.created_by = actor.id
        row.updated_by = actor.id

    session.add(row)
    _bump_parent_version(parent, actor)
    try:
        session.flush()
    except IntegrityError as exc:
        raise _integrity_error(info, exc) from exc

    serialized = gtfs_repository.serialize_rows(session, [row], resolver, dataset_id=dataset.id)[0]

    audit_service.record(
        session,
        action="CREATE",
        actor=actor,
        dataset=dataset,
        entity_type=info.name,
        entity_id=getattr(row, info.pk_attr),
        entity_gtfs_id=_gtfs_id_of(info, row),
        summary=_summarize(info, row),
        after=_audit_snapshot(info, serialized),
    )
    _touch_row_counts(session, dataset, info.name, delta=1)

    return serialized


def _apply_create_defaults(
    session: Session, dataset_id: int, info: TableInfo, values: dict[str, Any]
) -> None:
    """入力されなかった列を Service 層で埋める（新規作成）。

    2 つある。

    **`services.source`。** どのファイル由来かは calendar / calendar_dates の
    有無で決まる派生値であり、利用者に選ばせるものではない（spec も
    `editable=False`）。手で作った直後は行が無いので、次の操作（Calendar Editor
    で曜日を入れる）に合わせて `calendar` を置く。以降は `calendar_service` が
    `both` などへ更新する。

    **`stops.stop_code`（標柱の枝番）。** 画面は「+ 新規」で初期値を出すが、
    **列を非表示にしている人・API や CLI から作る人には届かない。** 空欄のまま
    作られた標柱は、あとから 1 件ずつ埋め直すことになる。ここで埋めれば
    入口がどこでも揃う（規則は `id_suggest_service` に置く。画面の提案と
    同じ規則にするため）。

    **`stop_times.pickup_type` / `drop_off_type`（乗車・降車）。** 空欄は GTFS
    上は「通常」（0）と同じ意味だが、大半の停車が通常乗降であり、値を明示
    しておくほうが Export やほかの API から見たときに読みやすい。
    `stop_sequence` はここに含めない — **必須列なので `resolve_input` が先に
    422 で止める**（このコードへ来る前に弾かれる）。提案は画面の「+ 新規」
    （`id_suggest_service.suggest_values`）だけが担う。
    """
    if info.name == "services" and "source" not in values:
        values["source"] = "calendar"

    if info.name == "stops" and not values.get("stop_code"):
        code = id_suggest_service.pole_code_for(
            session,
            dataset_id,
            stop_id=values.get("stop_id"),
            parent_pk=values.get("parent_station_pk"),
            location_type=values.get("location_type"),
        )
        if code is not None:
            values["stop_code"] = code

    if info.name == "stop_times":
        if values.get("pickup_type") is None:
            values["pickup_type"] = 0
        if values.get("drop_off_type") is None:
            values["drop_off_type"] = 0


def _check_single_row(session: Session, info: TableInfo, dataset_id: int) -> None:
    """1 行しか持てない表（`feed_info`）の 2 行目。

    **GTFS の仕様で 1 レコードである。** 2 行あるとどちらが効くのか決まらず、
    Export でも 1 行しか書けない。作れてしまう状態を塞ぐ（画面は設定フォームに
    しているが、API から作られる経路も同じ規則で守る）。
    """
    if not info.single_row:
        return

    existing = session.scalar(
        select(func.count()).select_from(info.model).where(info.model.dataset_id == dataset_id)
    )
    if (existing or 0) > 0:
        raise ConflictError(
            f"{info.name} は 1 件しか持てません（GTFS の仕様）。既にある行を編集してください。",
            code="ROW_EXISTS",
            details={"table": info.name},
        )


def _check_single_child(session: Session, info: TableInfo, values: dict[str, Any]) -> None:
    """親 1 件につき 1 行のテーブル（`jp_agency_info` / `jp_route_info`）の重複。

    親の pk をそのまま主キーにしているので、2 度目の作成は DB の主キー違反に
    なる。そのままでは「同じ値が既に存在します」としか言えず、**利用者は
    どの入力が悪いのか分からない。** ここで見て「その事業者の行は既にある、
    直すなら既存の行を編集する」と伝える。
    """
    if info.pk_attr != info.parent_attr or info.parent_attr is None:
        return
    parent_pk = values.get(info.parent_attr)
    if parent_pk is None:
        return

    column: InstrumentedAttribute[Any] = getattr(info.model, info.pk_attr)
    existing = session.execute(select(column).where(column == parent_pk)).scalar_one_or_none()
    if existing is None:
        return

    raise ConflictError(
        f"この{'事業者' if info.name == 'jp_agency_info' else 'ルート'}の行は既にあります。"
        "1 件につき 1 行なので、既存の行を編集してください。",
        code="ROW_EXISTS",
        details={"table": info.name, "pk": int(existing)},
    )


def _validate_new_stop_time_sequence(
    session: Session, info: TableInfo, values: dict[str, Any]
) -> None:
    """新規 stop_time の stop_sequence を既存行と衝突・逆転させない。

    同じ便の中で stop_sequence は順序そのものである。重複は DB の一意制約でも
    止まるが、利用者にどの入力が悪いか返すため先に検査する。既存の最大値より
    小さい値を許すと、黙って途中に割り込み前後の時刻と矛盾する行を作れるため、
    新規追加は末尾（最大値より大きい値）に限る。途中への追加・並べ替えは
    便詳細の停車列編集（全置換）で行う。
    """
    if info.name != "stop_times":
        return
    trip_pk = values.get("trip_pk")
    sequence = values.get("stop_sequence")
    if trip_pk is None or not isinstance(sequence, int):
        return
    from app.models.gtfs.core import StopTime

    sequences = list(
        session.scalars(select(StopTime.stop_sequence).where(StopTime.trip_pk == trip_pk))
    )
    if not sequences:
        return
    if sequence in sequences:
        raise ValidationError(
            "同じ便に同じ stop_sequence が既にあります。別の順序を指定してください。",
            details={"field": "stop_sequence", "stop_sequence": sequence},
        )
    maximum = max(sequences)
    if sequence <= maximum:
        raise ValidationError(
            f"stop_sequence はこの便の既存の最大値（{maximum}）より大きい値にしてください。"
            "途中への追加・並べ替えは便詳細の停車列編集で行ってください。",
            details={"field": "stop_sequence", "stop_sequence": sequence, "max_existing": maximum},
        )


def _reject_key_change(
    info: TableInfo, file_spec: FileSpec, row: Any, values: dict[str, Any]
) -> None:
    """主キーが親の pk であるテーブルで、親を差し替えようとした場合。

    `jp_agency_info` の `agency_id` を別の事業者に変えると、行の identity
    （= pk）が変わる。DB は通す（PK の UPDATE）が、**画面が持っている pk が
    黙って別の行を指すことになる。** 付け替えではなく「別の事業者の行を作り、
    元を消す」操作なので、そう伝えて拒否する。

    `stop_times` の `trip_id_pk`（便の付け替え）も拒否する。version は元の便の
    ものなのに新しい便の行が書き換わり、新しい便の version も進まないため。
    """
    if (
        info.name == "stop_times"
        and info.parent_attr in values
        and values[info.parent_attr] != getattr(row, info.parent_attr, None)
    ):
        field = next(
            (
                spec.name
                for spec in file_spec.fields
                if (spec.model_attr or spec.name) == info.parent_attr
            ),
            info.parent_attr,
        )
        raise ValidationError(
            "この停車時刻の便は変更できません。別の便に停車を足す場合は、"
            "その便へ新しい行を作成してください。",
            details={"table": info.name, "field": field},
        )

    if info.pk_attr != info.parent_attr or info.parent_attr is None:
        return
    if info.parent_attr not in values:
        return
    if values[info.parent_attr] == getattr(row, info.pk_attr):
        return

    # 入力欄に戻すため、モデル属性ではなく spec の列名で返す（`agency_id`）
    field = next(
        (
            spec.name
            for spec in file_spec.fields
            if (spec.model_attr or spec.name) == info.parent_attr
        ),
        info.parent_attr,
    )
    raise ValidationError(
        "この行の対象は変更できません。別の対象に付け替える場合は、"
        "その対象で新しい行を作り、この行を削除してください。",
        details={"table": info.name, "field": field},
    )


def _validate_stop_parent(
    session: Session, dataset_id: int, info: TableInfo, row: Any, values: dict[str, Any]
) -> None:
    if info.name != "stops":
        return
    if row is not None and not {"location_type", "parent_station_pk"} & values.keys():
        return
    from app.models.gtfs.core import Stop

    stop_type = values.get("location_type", getattr(row, "location_type", 0)) or 0
    parent_pk = values.get("parent_station_pk", getattr(row, "parent_station_pk", None))
    pk = getattr(row, "pk", None)
    error = None
    if parent_pk is None:
        if stop_type in (2, 3, 4):
            error = "この種別には親が必要です。"
    elif parent_pk == pk:
        error = "自分自身を親に指定することはできません。"
    elif stop_type == 1:
        error = "駅・ターミナルには親を指定できません。"
    else:
        parent = session.get(Stop, parent_pk)
        if parent is None or parent.dataset_id != dataset_id:
            error = "同じデータセットの親を選択してください。"
        elif parent.location_type != (0 if stop_type == 4 else 1):
            error = "種別に対応する親を選択してください。"
        elif parent.parent_station_pk == pk and pk is not None:
            error = "親子関係が循環します。"
    if error:
        raise ValidationError(error, details={"field": "parent_station"})
    if row is not None and stop_type != row.location_type:
        allowed_children = (4,) if stop_type == 0 else (0, 2, 3) if stop_type == 1 else ()
        children = select(Stop.pk).where(
            Stop.dataset_id == dataset_id, Stop.parent_station_pk == pk
        )
        if allowed_children:
            children = children.where(Stop.location_type.not_in(allowed_children))
        if session.scalar(children.limit(1)) is not None:
            raise ValidationError(
                "現在の子と整合しない種別には変更できません。",
                details={"field": "location_type"},
            )


def _check_row_integrity(info: TableInfo, row: Any, values: dict[str, Any]) -> None:
    """列どうしの整合を書き込み前に見る（要件11 / 18）。

    **編集では「後で Validation が拾う」に任せない。** 取り込みは原本を
    失わないために壊れた値も受け入れるが、画面で今まさに入力した値なら
    その場で直せる。受け入れてから ERROR を出すのは親切ではない。

    いま見ているのは `stop_times` の到着 ≦ 出発 だけである。この 1 行の中の
    整合であり、**停留所どうしの前後関係**（前の出発より前の到着）は
    Validation の `STOP_TIME_DECREASING` が便全体を見て判定する。
    """
    if info.name == "calendar":
        start = values.get("start_date", getattr(row, "start_date", None))
        end = values.get("end_date", getattr(row, "end_date", None))
        if start is not None and end is not None and start > end:
            raise ValidationError(
                "終了日は開始日以降にしてください。",
                details={"field": "end_date"},
            )
        return
    if info.name != "stop_times":
        return

    # 部分更新では、送られていない側は保存済みの値と比べる
    arrival = values.get("arrival_time", getattr(row, "arrival_time", None))
    departure = values.get("departure_time", getattr(row, "departure_time", None))
    if arrival is None or departure is None:
        return

    if departure < arrival:
        raise ValidationError(
            "出発時刻は到着時刻以降にしてください。",
            details={
                "field": "departure_time",
                "arrival_time": format_time(arrival),
                "departure_time": format_time(departure),
            },
        )


def update_row(
    session: Session,
    dataset: Dataset,
    table: str,
    pk: int,
    payload: dict[str, Any],
    *,
    actor: User | None = None,
) -> dict[str, Any]:
    """行を更新する。`version` 必須（API 設計 1-7）。"""
    info, resolver = gtfs_read_service.resolve_table(dataset, table)
    _require_editable(dataset, info)

    row = gtfs_read_service.get_model_row(session, dataset, table, pk)
    if info.has_version:
        # **更新対象の行もロックする。** stop_times のように親をロックする
        # 経路と比べ、Trip 自身の更新も同時に来たら後から来た側を 409 にする
        locked = session.scalars(
            select(info.model)
            .where(getattr(info.model, info.pk_attr) == pk)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()
        if locked is not None:
            row = locked
    parent: Any | None = None
    if info.name == "stop_times":
        parent_pk = getattr(row, info.parent_attr, None) if info.parent_attr else None
        parent = _lock_parent_for_update(session, info, parent_pk)
        # 親ロック取得後に子行を読み直す（待っている間に他者が書いた可能性）
        session.refresh(row)
    before = gtfs_repository.serialize_rows(session, [row], resolver, dataset_id=dataset.id)[0]

    expected = payload.get("version")
    parent = _check_version(
        row,
        info,
        expected if isinstance(expected, int) and not isinstance(expected, bool) else None,
        before,
        parent=parent,
    )

    values = resolve_input(info, resolver.file_spec, payload, partial=True)
    _link_jp_pattern(session, info, dataset.id, values)
    _validate_reference_targets(session, info, dataset.id, values)
    if (
        info.name == "stop_times"
        and "stop_sequence" in values
        and values["stop_sequence"] != getattr(row, "stop_sequence", None)
    ):
        raise ValidationError(
            "stop_sequence は行単位では変更できません。便詳細の停車列編集で並べ替えてください。",
            details={"field": "stop_sequence"},
        )
    _check_row_integrity(info, row, values)
    if info.name == "stop_times" and ("arrival_time" in values or "departure_time" in values):
        arrival = values.get("arrival_time", row.arrival_time)
        departure = values.get("departure_time", row.departure_time)
        stop_time_order.check_against_neighbors(
            session,
            trip_pk=row.trip_pk,
            sequence=int(row.stop_sequence),
            arrival=arrival,
            departure=departure,
            field_arrival="arrival_time" if "arrival_time" in values else "departure_time",
            field_departure="departure_time" if "departure_time" in values else "arrival_time",
        )
    _validate_stop_parent(session, dataset.id, info, row, values)
    _reject_key_change(info, resolver.file_spec, row, values)

    if info.gtfs_id_attr and info.gtfs_id_attr in values:
        _ensure_unique_gtfs_id(session, info, dataset.id, values[info.gtfs_id_attr], exclude_pk=pk)

    for attr, value in values.items():
        setattr(row, attr, value)
    _clear_raw_reference(info, values, row)
    if hasattr(row, "updated_by") and actor is not None:
        row.updated_by = actor.id
    _bump_parent_version(parent, actor)

    try:
        session.flush()
    except IntegrityError as exc:
        raise _integrity_error(info, exc) from exc

    after = gtfs_repository.serialize_rows(session, [row], resolver, dataset_id=dataset.id)[0]

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type=info.name,
        entity_id=pk,
        entity_gtfs_id=_gtfs_id_of(info, row),
        summary=f"{_summarize(info, row)} を更新（{', '.join(sorted(values))}）",
        before=_audit_snapshot(info, before),
        after=_audit_snapshot(info, after),
    )

    return after


def delete_row(
    session: Session,
    dataset: Dataset,
    table: str,
    pk: int,
    *,
    version: int | None,
    cascade: set[str],
    actor: User | None = None,
) -> dict[str, Any]:
    """行を削除する。

    **2 段階を強制する**（API 設計 1-8）。参照があれば既定で拒否し、
    利用者が消えるテーブルを名指しした場合のみ連鎖削除する。
    """
    info, resolver = gtfs_read_service.resolve_table(dataset, table)
    _require_editable(dataset, info)

    row = gtfs_read_service.get_model_row(session, dataset, table, pk)
    if info.has_version:
        locked = session.scalars(
            select(info.model)
            .where(getattr(info.model, info.pk_attr) == pk)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()
        if locked is not None:
            row = locked
    parent: Any | None = None
    if info.name == "stop_times":
        parent_pk = getattr(row, info.parent_attr, None) if info.parent_attr else None
        parent = _lock_parent_for_update(session, info, parent_pk)
        session.refresh(row)
    before = gtfs_repository.serialize_rows(session, [row], resolver, dataset_id=dataset.id)[0]
    parent = _check_version(row, info, version, before, parent=parent)

    counts = references.count_references(session, info, pk)
    blocking = references.blocking_references(counts, cascade)

    if blocking:
        raise ConflictError(
            "他のデータから参照されているため削除できません。",
            code="REFERENCED",
            details={
                "deletable": False,
                "references": [item.to_dict() for item in counts],
                "blocking": [item.reference.table for item in blocking],
                "hint": "cascade に消してよいテーブル名を明示してください。",
            },
        )

    total_cascade = sum(
        item.count
        for item in counts
        if item.reference.table in cascade or item.reference.mode == "cascade"
    )
    if total_cascade > CASCADE_SYNC_LIMIT:
        raise ConflictError(
            f"連鎖して削除される行が多すぎます（{total_cascade:,} 行）。"
            "対象を絞ってから削除してください。",
            code="TOO_MANY_ROWS",
            details={"rows": total_cascade, "limit": CASCADE_SYNC_LIMIT},
        )

    auto_deleted = references.cascade_deleted_counts(session, info, pk, counts)
    try:
        applied = references.apply_cascade(session, info, pk, counts, cascade)
    except IntegrityError as exc:
        # 連鎖指定が足りず、子の RESTRICT が残った場合も 500 にしない
        raise ConflictError(
            "参照が残っているため削除できませんでした。",
            code="REFERENCED",
            details={"table": info.name, "pk": pk},
        ) from exc
    summary = _summarize(info, row)
    gtfs_id = _gtfs_id_of(info, row)

    session.delete(row)
    _bump_parent_version(parent, actor)
    try:
        session.flush()
    except IntegrityError as exc:
        raise ConflictError(
            "参照が残っているため削除できませんでした。",
            code="REFERENCED",
            details={"table": info.name, "pk": pk},
        ) from exc

    cascaded = {**auto_deleted, **applied}

    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        dataset=dataset,
        entity_type=info.name,
        entity_id=pk,
        entity_gtfs_id=gtfs_id,
        summary=_delete_summary(summary, cascaded),
        before=_audit_snapshot(info, before),
        after={"cascaded": cascaded},
    )

    _touch_row_counts(session, dataset, info.name, delta=-1)
    for table_name, count in cascaded.items():
        _touch_row_counts(session, dataset, table_name, delta=-count)

    return {
        "deleted": before,
        "cascaded": cascaded,
        "trip_version": parent.version if parent is not None else None,
    }


def _delete_summary(summary: str, cascaded: dict[str, int]) -> str:
    if not cascaded:
        return f"{summary} を削除"
    detail = "、".join(f"{table} {count}件" for table, count in cascaded.items())
    return f"{summary} を削除（連鎖: {detail}）"


def _integrity_error(info: TableInfo, exc: IntegrityError) -> AppError:
    """DB の制約違反を利用者向けのエラーへ翻訳する。

    例外の文面をそのまま見せない（内部情報が漏れるし、原因も伝わらない）。
    """
    text = str(exc.orig).lower()

    if "unique" in text or "duplicate key" in text:
        return ConflictError(
            "同じ値が既に存在します。",
            code="DUPLICATE_GTFS_ID",
            details={"table": info.name},
        )
    if "foreign key" in text:
        return ValidationError(
            "参照先が存在しません。",
            details={"table": info.name},
        )
    if "check constraint" in text:
        return ValidationError(
            "入力値が制約を満たしていません。",
            details={"table": info.name},
        )

    logger.warning(
        "unmapped integrity error",
        extra={"extra_fields": {"table": info.name, "error": type(exc.orig).__name__}},
    )
    return ValidationError("保存できませんでした。入力内容を確認してください。")


def _touch_row_counts(session: Session, dataset: Dataset, table: str, *, delta: int) -> None:
    """行数キャッシュを差分更新する（設計書 E-3）。

    `stop_times` の `COUNT(*)` は数百万行で秒単位かかるため、一覧の総件数は
    キャッシュを使う。編集のたびに数え直さず、ここで差分を当てる。
    ずれは Validation 実行時に再同期する。
    """
    if delta == 0:
        return

    counts = dict(dataset.row_counts or {})
    current = int(counts.get(table, 0))
    counts[table] = max(0, current + delta)
    dataset.row_counts = counts
    session.flush()


__all__ = [
    "CASCADE_SYNC_LIMIT",
    "create_row",
    "delete_row",
    "references_of",
    "update_row",
]
