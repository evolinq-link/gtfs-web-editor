"""新規行の初期値（手でフィードを作るとき / API 設計 6-11）。

2 種類ある。

  1. **次の GTFS ID**（このモジュールの主題）
  2. **事業者情報**（Project に 1 度入れた会社概要 / 設計書 E-10）

2 を混ぜるのは、画面から見れば「+ 新規 を押したときに埋まっている値」という
1 つの話であり、入り口が 2 つあると片方を忘れるからである。

**サーバで数える。** 画面は 1 ページ分（既定 50 行）しか持っていないので、
フロントで「最大値 + 1」を求めると飛び番や重複を作る。ID の一意性は Dataset
全体の話であり、全体を見られる場所で決めるほかない。

**提案であって強制ではない。** 返した値は入力欄の初期値として置くだけで、
利用者は上書きできる。事業者に既存の番号体系（標柱番号）があるなら、それを
使うほうが常に正しい（README「停留所 ID の付け方」）。

停留所だけ扱いが特別である。GTFS-JP は同名の複数の標柱を 1 つの停留所として
案内するために **親子 2 階層**を使う。

    停留所（親 / location_type=1）   stop_id = 1
      標柱（子 / location_type=0）   stop_id = 1_01, stop_code = 01
      標柱                           stop_id = 1_02, stop_code = 02

したがって「次の ID」は**親を選んでいるかどうかで変わる**。親を選んでいれば
その中の枝番、選んでいなければ新しい停留所の番号である。
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import ARRAY, BigInteger, Text, cast, func, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.errors import ValidationError
from app.gtfs.tables import TABLES, TableInfo
from app.models.dataset import Dataset
from app.models.project import ProjectAgencyProfile
from app.services import gtfs_read_service

# 標柱の枝番の区切りと桁数。`1_01` の形にする。
#
# **2 桁に収める（01〜99）。** 枝番は `stop_code`（利用者に案内する番号）にも
# 入れるので、桁が揃っていないと案内の見た目が崩れる。1 つの停留所に 100 本の
# 標柱が立つことは実務上ないが、越えたときは**黙って 3 桁にせず提案をやめる**
# （番号体系を機械が勝手に変えない）。
POLE_SEPARATOR = "_"
POLE_DIGITS = 2
POLE_MAX = 99

# 末尾の数字と、その前の部分（接頭辞）。`A12` → ("A", "12")、`12` → ("", "12")
_TRAILING_NUMBER = r"^(.*?)(\d+)$"
# 接頭辞を許さない形。1 番目の群は必ず空になる（`12` だけが一致し `1_01` は外れる）
_NUMBER_ONLY = r"^()(\d+)$"

# bigint に収まる桁数。これを超える数字列は SQL の集計から除く
MAX_NUMBER_DIGITS = 18

# **「連番らしい ID」にしか提案しない。** 実データで確かめた失敗が根拠である。
#
#   agency_id = 7230001002032   … 法人番号。+1 して別の法人の番号を作ってしまう
#   trip_id   = 1平日・土日祝_10時00分_系統101002
#                               … 系統と時刻を埋め込んだ ID。末尾を進めても無意味
#
# どちらも「末尾が数字」なので形だけでは連番と区別できない。そこで**桁数と
# 接頭辞の長さで線を引く**。1〜6 桁の数字に短い接頭辞（`SHP0001` の `SHP`）が
# 付く程度なら採番体系、それを超えるなら意味のある ID とみなして手入力に任せる。
MAX_SERIES_DIGITS = 6
MAX_SERIES_PREFIX = 8

# **最初の 1 件の ID を作らないテーブル。**
#
# 空の表では「既存の続き」が無いので普通は `1` から始める。しかし `agency_id` は
# 日本では**法人番号**を使う慣行があり、`1` を置くと意味のない ID を勧めることに
# なる（既存の番号を +1 しないのと同じ理由）。事業者情報（設計書 E-10）に法人番号を
# 入れておけばそちらが配られる。
#
# `service_id` も同じ理由で外す。こちらは連番ではなく「平日」「土日祝」等の
# 意味のある名前を付ける ID であり（`app/gtfs/tables.py::_SERVICES_SPEC` の
# `suggestions` 参照）、空欄の表に `1` を初期値として置くと、その候補
# （`<datalist>`）を選ぶ前に埋まった数字を消す一手間が増えるだけで、
# `agency_id` と同じく「意味の無い ID を機械が勧める」失敗になる。
NO_FIRST_ID_TABLES = frozenset({"agency", "services"})

# 枝番を `stop_id` の末尾から読むための正規表現（Python 側）
_TAIL_DIGITS = re.compile(r"(\d+)$")
# `1_07` の `07`。区切りの後ろにある数字だけを枝番とみなす
_TAIL_AFTER_SEPARATOR = re.compile(rf"{re.escape(POLE_SEPARATOR)}(\d+)$")

# 候補が既に使われていたときにずらす回数の上限。これを超えたら提案をやめる
# （虫食いの多い ID 体系で延々と探すより、空欄のまま手で入れてもらうほうがよい）
MAX_PROBES = 100


def suggest_values(
    session: Session,
    dataset: Dataset,
    table: str,
    *,
    parent_pk: int | None = None,
    typed_id: str | None = None,
) -> dict[str, str]:
    """新規行の入力欄に置く初期値。提案できなければ空の辞書。

    返すのは**列名 → 文字列**である。停留所では `stop_id` と `stop_code` の
    2 つを返すことがあるため、単一の値ではなく辞書にしている。

    `typed_id` は**利用者が既に打った ID**。停留所では、そこから枝番を読んで
    `stop_code` だけを返す。**画面が保存後に驚かないようにするため**である。
    作成時にサーバが埋める規則（`pole_code_for`）と同じ値を、保存前に見せる。
    """
    info, _ = gtfs_read_service.resolve_table(dataset, table)

    if info.name == "stop_times":
        # **GTFS ID を持たないが、便の中の順序という提案ができる。** 他の表と
        # 違い「次の ID」ではなく「その便で次に大きい stop_sequence」を返す
        return _suggest_stop_time(session, dataset.id, parent_pk)

    if info.gtfs_id_attr is None:
        # ID を持たない他の表（calendar など）。提案できるものが無い
        return {}

    if parent_pk is not None and info.name != "stops":
        raise ValidationError(
            "parent_pk は stops または stop_times でのみ使えます。",
            details={"table": info.name, "field": "parent_pk"},
        )

    if info.name == "stops":
        if typed_id:
            # ID は利用者が決めている。**上書きの提案はしない**（打った値を
            # 消しに行くことになる）。付随して決まる枝番だけを返す
            code = pole_code_for(
                session, dataset.id, stop_id=typed_id, parent_pk=parent_pk, location_type=None
            )
            return {} if code is None else {"stop_code": code}
        return _suggest_stop(session, info, dataset.id, parent_pk)

    value = _next_in_series(session, info, dataset.id)
    return {} if value is None else {info.gtfs_id_attr: value}


def profile_values(session: Session, dataset: Dataset, table: str) -> dict[str, str]:
    """事業者情報（Project）から入る初期値（設計書 E-10）。

    **同じ会社の情報を 1 つのフィードの中で最大 4 回打つ**ことになるため、
    Project に 1 度入れたものを配る。

      agency          事業者名・URL・電話・メール・運賃 URL・法人番号
      feed_info       提供者名・URL（未設定なら事業者の値を使う）
      attributions    組織名・URL・電話・メール
      jp_agency_info  正式名称・郵便番号・住所・代表者（旧版）

    **既にある行は書き換えない。** これは「新規行の入力欄に置く値」であって、
    Dataset のデータと繋がっているわけではない。事業者情報を直しても過去の
    Dataset は変わらない（公開済みのフィードが黙って変わらないようにする）。
    """
    profile = session.get(ProjectAgencyProfile, dataset.project_id)
    if profile is None:
        return {}

    name = profile.agency_name
    url = profile.agency_url

    mapping: dict[str, dict[str, str | None]] = {
        "agency": {
            "agency_id": profile.agency_id,
            "agency_name": name,
            "agency_url": url,
            "agency_phone": profile.agency_phone,
            "agency_email": profile.agency_email,
            "agency_fare_url": profile.agency_fare_url,
        },
        "feed_info": {
            # 事業者と公開者が同じなら事業者の値でよい（別なら profile 側で分ける）
            "feed_publisher_name": profile.publisher_name or name,
            "feed_publisher_url": profile.publisher_url or url,
            "feed_contact_email": profile.agency_email,
        },
        "attributions": {
            "organization_name": name,
            "attribution_url": url,
            "attribution_email": profile.agency_email,
            "attribution_phone": profile.agency_phone,
        },
        "jp_agency_info": {
            "agency_official_name": profile.official_name or name,
            "agency_zip_number": profile.zip_number,
            "agency_address": profile.address,
            "agency_president_pos": profile.president_pos,
            "agency_president_name": profile.president_name,
        },
    }

    return {key: value for key, value in mapping.get(table, {}).items() if value}


def new_row_defaults(
    session: Session,
    dataset: Dataset,
    table: str,
    *,
    parent_pk: int | None = None,
    typed_id: str | None = None,
) -> dict[str, str]:
    """新規行の初期値をまとめて返す（ID + 事業者情報 + 参照先の事業者）。

    **ID を優先する。** 事業者情報に `agency_id`（法人番号）があればそれを使い、
    無ければ ID の提案が入る。両方が同じ列を埋めることは `agency` でだけ
    起こりうるので、そこは会社概要のほうが正しい（法人番号は採番できない）。
    """
    info, _ = gtfs_read_service.resolve_table(dataset, table)
    ids = suggest_values(session, dataset, table, parent_pk=parent_pk, typed_id=typed_id)
    return {
        **_agency_reference_default(session, dataset.id, info),
        **ids,
        **profile_values(session, dataset, table),
    }


def _agency_reference_default(session: Session, dataset_id: int, info: TableInfo) -> dict[str, str]:
    """`routes` / `fare_attributes` / `attributions` の `agency_id` を埋める。

    GTFS ではこの `agency_id` は複数事業者がいるときだけ必須で、単一事業者の
    Dataset では省略しても仕様上は正当である。しかし外部バリデータ
    （MobilityData 等）は「推奨列が無い」と指摘し、選ぶ先も事業者が1つしか
    無ければ迷う余地が無い。事業者が **ちょうど1つ** に決まっている Dataset
    でだけ、その事業者を新規行の初期値として埋める（複数になれば提案は
    出なくなり、これまで通り手で選ぶ）。
    """
    reference = next(
        (r for r in info.references if r.field == "agency_id" and r.table == "agency"), None
    )
    if reference is None:
        return {}

    agency_info = TABLES["agency"]
    agencies = (
        session.execute(
            select(agency_info.model.pk).where(agency_info.model.dataset_id == dataset_id).limit(2)
        )
        .scalars()
        .all()
    )
    if len(agencies) != 1:
        return {}

    return {"agency_id": str(agencies[0])}


# -----------------------------------------------------------------------------
# 発着時刻（便の中の順序）
# -----------------------------------------------------------------------------
def _suggest_stop_time(session: Session, dataset_id: int, parent_pk: int | None) -> dict[str, str]:
    """stop_times の次の `stop_sequence`（同じ便の中で最大 + 1）。

    **`parent_pk` はここでは便（trip）の pk を指す。** stop_times は GTFS ID
    を持たないので「ID の続き」という考え方が当てはまらず、代わりに
    「その便の中で何番目か」が決まる。便を選んでいなければ提案しない
    （どの便の続きかが決まらない）。
    """
    if parent_pk is None:
        return {}

    trip_info = TABLES["trips"]
    exists = session.scalar(
        select(func.count())
        .select_from(trip_info.model)
        .where(trip_info.model.pk == parent_pk, trip_info.model.dataset_id == dataset_id)
    )
    if not exists:
        raise ValidationError(
            "親の便が見つかりません（この Dataset 内にありません）。",
            details={"field": "parent_pk", "value": parent_pk},
        )

    stop_time_info = TABLES["stop_times"]
    # **`stop_times` は `dataset_id` を持たない**（設計書 D-10）。便の pk が
    # 既に Dataset 内に確認済みなので、`trip_pk` だけで絞ってよい
    highest = session.scalar(
        select(func.max(stop_time_info.model.stop_sequence)).where(
            stop_time_info.model.trip_pk == parent_pk
        )
    )
    return {"stop_sequence": str((highest or 0) + 1)}


# -----------------------------------------------------------------------------
# 停留所（親子 2 階層）
# -----------------------------------------------------------------------------
def _suggest_stop(
    session: Session, info: TableInfo, dataset_id: int, parent_pk: int | None
) -> dict[str, str]:
    if parent_pk is None:
        return _suggest_new_stop_group(session, info, dataset_id)

    parent_id = session.scalar(
        select(info.model.stop_id).where(
            info.model.pk == parent_pk, info.model.dataset_id == dataset_id
        )
    )
    if parent_id is None:
        raise ValidationError(
            "親の停留所が見つかりません（この Dataset 内にありません）。",
            details={"field": "parent_pk", "value": parent_pk},
        )

    # **親に標柱を指定された場合も破綻させない。** `parent_station` が
    # location_type=0 の行を指すのは GTFS としては誤りだが（Validation が
    # 指摘する）、その誤りに合わせて `10_01_01` のような 3 階層の ID を
    # 作ってしまうと、誤りが 2 つになる。停留所番号のほうまで戻して数える。
    prefix = _group_of(str(parent_id))

    index = _next_pole_index(session, info, dataset_id, parent_pk, prefix)

    # 停留所の中で枝番が重複しないこと（`stop_code` の一意性）と、
    # `stop_id` が Dataset 内で一意であることの両方を確かめる
    while index <= POLE_MAX:
        code = str(index).zfill(POLE_DIGITS)
        candidate = f"{prefix}{POLE_SEPARATOR}{code}"
        if not _exists(session, info, dataset_id, candidate):
            return {"stop_id": candidate, "stop_code": code}
        index += 1

    return {}


def pole_code_for(
    session: Session,
    dataset_id: int,
    *,
    stop_id: Any,
    parent_pk: Any,
    location_type: Any,
) -> str | None:
    """作成時に `stop_code` を埋める値（`01`〜`99`）。埋めないなら `None`。

    **画面の提案と同じ規則をここに置く。** 「+ 新規」の初期値は列を表示して
    いる人にしか届かない。API や CLI から作った行、列を隠している人の行が
    空欄のまま残ると、あとから 1 件ずつ埋め直すことになる。

    決め方は 3 段。

      1. `location_type=1`（停留所グループ）… **埋めない。**
         グループは標柱ではないので、枝番を持つ意味がない
      2. `stop_id` が `1_07` の形 … その `07` を使う。**利用者が決めた ID と
         食い違わせない。** 「次の空き番は 03」だとしても、ID が 07 なら 07 が
         案内される番号である
      3. 親が指定されている … その停留所の中の次の空き番

    どれにも当てはまらない（親も枝番も無い）場合は埋めない。停留所番号の
    分からない標柱に `01` を与えると、**存在しないグループの 1 本目**を
    名乗らせることになる。
    """
    if _as_int(location_type) == 1:
        return None

    tail = _TAIL_AFTER_SEPARATOR.search(str(stop_id)) if stop_id else None
    if tail is not None:
        index = int(tail.group(1))
        if 1 <= index <= POLE_MAX:
            return str(index).zfill(POLE_DIGITS)

    parent = _as_int(parent_pk)
    if parent is None:
        return None

    info = TABLES["stops"]
    parent_id = session.scalar(
        select(info.model.stop_id).where(
            info.model.pk == parent, info.model.dataset_id == dataset_id
        )
    )
    if parent_id is None:
        return None

    index = _next_pole_index(session, info, dataset_id, parent, _group_of(str(parent_id)))
    return str(index).zfill(POLE_DIGITS) if index <= POLE_MAX else None


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _group_of(stop_id: str) -> str:
    """`10_01` → `10`（停留所番号）。枝番が無ければそのまま。"""
    head, _, tail = stop_id.rpartition(POLE_SEPARATOR)
    return head if head and tail.isdigit() else stop_id


def _suggest_new_stop_group(session: Session, info: TableInfo, dataset_id: int) -> dict[str, str]:
    """親を選んでいないとき = **新しい停留所**の番号。

    体系が 2 通りあるので、既存データがどちらかを見て合わせる。

      親子 2 階層     親 `1` `2` `3` … 子 `1_01`
                      → 純粋な数字の系列があるので、その次（`4`）を返す
      枝番フラット    `10_01` `10_02` `11_01` …（親の行を作らない）
                      → 実在の GTFS-JP データで多い形。次は `12_01` を返す

    **既にあるデータの形に合わせるのが要点である。** 空の Dataset へ勝手に
    どちらかを押し付けず、1 行も無ければ単に `1` を返す。
    """
    numeric = _next_in_series(session, info, dataset_id, numeric_only=True)
    if numeric is not None:
        return {"stop_id": numeric}

    group = _highest_stop_group(session, info, dataset_id)
    if group is not None:
        code = "1".zfill(POLE_DIGITS)
        return {"stop_id": f"{group + 1}{POLE_SEPARATOR}{code}", "stop_code": code}

    return {}


def _highest_stop_group(session: Session, info: TableInfo, dataset_id: int) -> int | None:
    """`10_01` のような ID の**停留所番号のほう**の最大値。"""
    pattern = rf"^(\d{{1,{MAX_SERIES_DIGITS}}}){POLE_SEPARATOR}\d+$"
    matched: Any = func.regexp_match(info.model.stop_id, pattern, type_=ARRAY(Text))

    highest = session.scalar(
        select(func.max(cast(matched[1], BigInteger)))
        .select_from(info.model)
        .where(info.model.dataset_id == dataset_id, info.model.stop_id.op("~")(pattern))
    )
    return None if highest is None else int(highest)


def _next_pole_index(
    session: Session, info: TableInfo, dataset_id: int, parent_pk: int, prefix: str
) -> int:
    """その停留所に属する標柱の枝番の次の値。

    **2 通りの数え方を合わせる。** 親子 2 階層なら `parent_station` で辿れるが、
    実在の GTFS-JP データに多い枝番フラット（親の行を作らない）では辿れない。
    そこで `parent_station` の子と、**同じ停留所番号を持つ ID**（`10_%`）の
    両方を見る。片方だけだと、既にある `10_02` に重ねて `10_02` を提案する。

    `stop_id` の末尾と `stop_code` の**両方**から読む。`stop_code` だけに
    枝番が入っている行があると、`stop_id` だけを見ていては重複する。
    """
    # LIKE は `_` をワイルドカードとして扱うため正規表現で当てる
    pattern = rf"^{re.escape(prefix)}{re.escape(POLE_SEPARATOR)}\d+$"

    rows = session.execute(
        select(info.model.stop_id, info.model.stop_code).where(
            info.model.dataset_id == dataset_id,
            or_(
                info.model.parent_station_pk == parent_pk,
                info.model.stop_id.op("~")(pattern),
            ),
        )
    ).all()

    highest = 0
    for stop_id, stop_code in rows:
        for value in (stop_id, stop_code):
            if value is None:
                continue
            tail = _TAIL_DIGITS.search(str(value))
            if tail is not None:
                highest = max(highest, int(tail.group(1)))
    return highest + 1


# -----------------------------------------------------------------------------
# 汎用（末尾の数字を 1 つ進める）
# -----------------------------------------------------------------------------
def _next_in_series(
    session: Session,
    info: TableInfo,
    dataset_id: int,
    *,
    numeric_only: bool = False,
) -> str | None:
    """既存の ID の**主な系列**を見つけて次の値を作る。

    `A1, A2, A3` なら `A4`、`0001, 0002` なら `0003`（桁を保つ）。
    `WEEKDAY` のように数字で終わらない ID しか無ければ `None` を返す。
    **推測で `WEEKDAY2` のような値を作らない。** 意味のある ID を機械が
    延長すると、かえって直しにくい。

    **集計は SQL で行う。** `trips` は数万行になりうるので、ID を全部
    アプリへ運んで数えるわけにはいかない（要件36）。
    """
    series = _pick_series(session, info, dataset_id, numeric_only=numeric_only)
    if series is None:
        if info.name in NO_FIRST_ID_TABLES:
            return None
        return "1" if _count(session, info, dataset_id) == 0 else None

    prefix, number, width = series
    for _ in range(MAX_PROBES):
        number += 1
        candidate = f"{prefix}{str(number).zfill(width)}"
        if not _exists(session, info, dataset_id, candidate):
            return candidate
    return None


def _pick_series(
    session: Session, info: TableInfo, dataset_id: int, *, numeric_only: bool
) -> tuple[str, int, int] | None:
    """(接頭辞, 最大の数値, ゼロ埋めの桁数)。系列が無ければ None。

    複数の体系が混在する場合は**行数が多いほう**を採る。`1, 2, 3` に混ざった
    1 件の `TEMP9` に引っ張られないようにするためである。
    """
    column = _id_column(info)
    pattern = _NUMBER_ONLY if numeric_only else _TRAILING_NUMBER
    matched: Any = func.regexp_match(column, pattern, type_=ARRAY(Text))
    prefix = matched[1]
    digits = matched[2]

    statement = (
        select(
            prefix.label("prefix"),
            func.max(cast(digits, BigInteger)).label("highest"),
            # **ゼロ埋めは維持する。** `0007` の次を `8` にすると桁が揃わず、
            # 表計算を経由したときに別の ID として扱われる事故が起きやすい。
            func.min(func.length(digits)).label("shortest"),
            func.max(func.length(digits)).label("longest"),
            func.bool_or(digits.like("0%")).label("padded"),
            func.count().label("rows"),
        )
        .select_from(info.model)
        .where(column.op("~")(pattern), func.length(digits) <= MAX_NUMBER_DIGITS)
        .group_by(prefix)
        # 行数が同じなら接頭辞の短いほう（素の連番）を優先する
        .order_by(func.count().desc(), func.length(prefix).asc())
        .limit(1)
    )
    if hasattr(info.model, "dataset_id"):
        statement = statement.where(info.model.dataset_id == dataset_id)

    row = session.execute(statement).first()
    if row is None or row.highest is None:
        return None

    prefix = str(row.prefix or "")
    if int(row.longest) > MAX_SERIES_DIGITS or len(prefix) > MAX_SERIES_PREFIX:
        # 連番ではなく意味のある ID。機械で延長しない（上の注記）
        return None

    width = row.shortest if row.padded and row.shortest == row.longest else 0
    return prefix, int(row.highest), int(width)


def _count(session: Session, info: TableInfo, dataset_id: int) -> int:
    statement = select(func.count()).select_from(info.model)
    if hasattr(info.model, "dataset_id"):
        statement = statement.where(info.model.dataset_id == dataset_id)
    return int(session.scalar(statement) or 0)


def _id_column(info: TableInfo) -> InstrumentedAttribute[str]:
    column = getattr(info.model, info.gtfs_id_attr or "", None)
    if not isinstance(column, InstrumentedAttribute):
        raise ValidationError(
            "このテーブルには GTFS ID の列がありません。", details={"table": info.name}
        )
    return column


def _exists(session: Session, info: TableInfo, dataset_id: int, value: str) -> bool:
    column = _id_column(info)
    statement = select(func.count()).select_from(info.model).where(column == value)
    if hasattr(info.model, "dataset_id"):
        statement = statement.where(info.model.dataset_id == dataset_id)
    return (session.scalar(statement) or 0) > 0


__all__ = ["new_row_defaults", "pole_code_for", "profile_values", "suggest_values"]
