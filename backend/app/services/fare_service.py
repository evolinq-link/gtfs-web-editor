"""運賃の設定（方式ごとの入力を支える / 要件18 の系 / UI 設計 13章）。

**運賃は方式ごとに入力の形がまったく違う。** 汎用の表（`fare_attributes` /
`fare_rules` を 1 行ずつ）で入れさせると、均一運賃なら 1 行で済むところに
路線ぶんの規則を手で足させ、ゾーン制ならゾーンの組を頭の中で数え上げさせる
ことになる。ここは方式ごとの操作を 1 つの単位として受ける。

**格納先は GTFS そのまま**（`fare_attributes` / `fare_rules` / `stops.zone_id`）。
画面のために別のテーブルを作らない。作ると Export の真実が 2 つになる。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError, ValidationError
from app.gtfs.numeric import MAX_CURRENCY_AMOUNT, is_valid_currency_amount
from app.models.dataset import Dataset
from app.models.gtfs.core import Route, Shape, Stop, StopTime, Trip
from app.models.gtfs.optional import FareAttribute, FareRule
from app.models.user import User
from app.services import audit_service, dataset_service

# 支払い方法（GTFS）。0 = 乗車時、1 = 降車時
PAYMENT_ON_BOARD = 0
PAYMENT_BEFORE_BOARDING = 1

DEFAULT_CURRENCY = "JPY"

# ゾーン × ゾーンの表として編集できる上限。
#
# **対キロ制のデータはゾーンが停留所と同じ数だけある。** 実フィードで
# 1,034 ゾーン / 54,786 規則という例があり、表にすると 100 万個の入力欄になる
# （画面が固まる）。上限を超えたら表を出さず、そう伝える。
MATRIX_ZONE_LIMIT = 40

# 路線の運賃一覧を読める規模。実運用の最大は 60 停留所前後（3,540 組）を想定。
# それより大きい路線は一覧ではなく件数と抜けの確認に絞る（UI 設計 13-4）。
ROUTE_FARE_LIST_LIMIT = 4_000


def _validate_transfers(transfers: int | None) -> None:
    if transfers is not None and transfers not in (0, 1, 2):
        raise ValidationError(
            "乗換回数は 0・1・2 のいずれか、または未指定にしてください。",
            details={"field": "transfers", "value": transfers},
        )


def _price(value: Any) -> Decimal:
    """金額を Decimal にする。**float を経由させない**（丸め誤差を持ち込まない）。"""
    try:
        price = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError(
            "金額は数値で指定してください。", details={"field": "price", "value": value}
        ) from exc
    if not price.is_finite():
        raise ValidationError(
            "金額は有限の数値で指定してください。", details={"field": "price", "value": value}
        )
    if price < 0:
        raise ValidationError("金額は 0 以上で指定してください。", details={"field": "price"})
    if not is_valid_currency_amount(price):
        raise ValidationError(
            f"金額は {MAX_CURRENCY_AMOUNT} 未満で指定してください。",
            details={"field": "price", "value": value},
        )
    return price


def fare_id_for(price: Decimal, currency: str = DEFAULT_CURRENCY) -> str:
    """金額から `fare_id` を作る（`200` → `JPY200`）。

    **同じ金額に 1 つの `fare_id`。** 区間ごとに別の ID を振ると、対キロ制で
    区間の数だけ `fare_attributes` が増える（実フィードでは数千行になる）。
    金額が同じなら 1 行で足りる。
    """
    normalized = price.normalize()
    text = f"{normalized:f}"
    # 整数なら小数点を出さない（`200.0000` ではなく `200`）
    return f"{currency}{text}"


def summary(session: Session, dataset: Dataset) -> dict[str, Any]:
    """いまの運賃設定の要約（どの方式に見えるか）。

    **方式は宣言ではなく形から読む。** GTFS に「この feed は均一運賃」と書く欄は
    無く、`fare_rules` の形（規則が無い / ゾーンを指す / 路線を指す）で決まる。
    画面はこの推定を出発点にする（決め打ちにはしない）。
    """
    fares = session.scalars(
        select(FareAttribute).where(FareAttribute.dataset_id == dataset.id)
    ).all()
    rules = session.scalars(select(FareRule).where(FareRule.dataset_id == dataset.id)).all()

    zone_rules = [rule for rule in rules if rule.origin_id or rule.destination_id]
    route_rules = [rule for rule in rules if rule.route_pk is not None and not rule.origin_id]

    zones = session.execute(
        select(Stop.zone_id, func.count())
        .where(Stop.dataset_id == dataset.id, Stop.zone_id.isnot(None), Stop.zone_id != "")
        .group_by(Stop.zone_id)
        .order_by(Stop.zone_id)
    ).all()
    zone_labels = _zone_labels(session, dataset, [str(row[0]) for row in zones])

    if not fares:
        method = "none"
    elif zone_rules:
        method = "zone"
    elif len(fares) == 1 and not zone_rules:
        method = "flat"
    else:
        # 金額が複数あってゾーンを使っていない = 路線ごと、または対キロ制の途中
        method = "mixed"

    return {
        "method": method,
        "fare_count": len(fares),
        "rule_count": len(rules),
        "zone_rule_count": len(zone_rules),
        "route_rule_count": len(route_rules),
        "zones": [
            {
                "zone_id": row[0],
                "label": zone_labels.get(str(row[0]), str(row[0])),
                "stop_count": int(row[1]),
            }
            for row in zones
        ],
        "fares": [
            {
                "pk": item.pk,
                "fare_id": item.fare_id,
                "price": f"{Decimal(item.price).normalize():f}",
                "currency_type": item.currency_type,
                "payment_method": item.payment_method,
                "transfers": item.transfers,
            }
            for item in sorted(fares, key=lambda item: Decimal(item.price))
        ],
        # 均一運賃として読める場合の現在値（画面の初期値に使う）
        "flat": (
            {
                "price": f"{Decimal(fares[0].price).normalize():f}",
                "currency_type": fares[0].currency_type,
                "payment_method": fares[0].payment_method,
                "transfers": fares[0].transfers,
            }
            if len(fares) == 1
            else None
        ),
    }


def plan_flat(
    session: Session,
    dataset: Dataset,
    *,
    price: Any,
    currency: str,
    payment_method: int,
    transfers: int | None,
    route_pks: list[int] | None,
) -> dict[str, Any]:
    """均一運賃にしたときに何が起きるかを先に返す（適用はしない）。

    **消えるものを先に見せる**（要件16）。均一運賃へ切り替える操作は、いまある
    運賃と規則を置き換えることになる。件数を見ずに押させない。
    """
    value = _price(price)
    _validate_transfers(transfers)
    fares = session.scalars(
        select(FareAttribute).where(FareAttribute.dataset_id == dataset.id)
    ).all()
    rules = session.scalars(select(FareRule).where(FareRule.dataset_id == dataset.id)).all()

    keep_fare = next((item for item in fares if item.fare_id == fare_id_for(value, currency)), None)

    return {
        "fare_id": fare_id_for(value, currency),
        "price": f"{value.normalize():f}",
        "currency_type": currency,
        "payment_method": payment_method,
        "transfers": transfers,
        # 既にある運賃のうち、この操作で消えるもの
        "removed_fares": [
            {"fare_id": item.fare_id, "price": f"{Decimal(item.price).normalize():f}"}
            for item in fares
            if item is not keep_fare
        ],
        "removed_rules": len(rules),
        "route_count": len(route_pks) if route_pks else 0,
        "applies_to_all": not route_pks,
    }


def apply_flat(
    session: Session,
    dataset: Dataset,
    *,
    price: Any,
    currency: str = DEFAULT_CURRENCY,
    payment_method: int = PAYMENT_ON_BOARD,
    transfers: int | None = None,
    route_pks: list[int] | None = None,
    actor: User | None = None,
) -> dict[str, Any]:
    """均一運賃に設定する。

    **1 つの操作にする。** 「運賃を 1 行作り、いらない規則を消し、必要なら路線
    ぶんの規則を作る」を利用者に順番でやらせない（途中で止まると、運賃はあるが
    規則が合っていない状態になる）。

    `route_pks` を渡すと路線ごとの規則を作る。省略すると規則を作らない
    （GTFS では規則が無い運賃は全便に適用される = 均一運賃の素直な表現）。
    """
    dataset_service.ensure_editable(dataset)

    value = _price(price)
    if payment_method not in (PAYMENT_ON_BOARD, PAYMENT_BEFORE_BOARDING):
        raise ValidationError(
            "支払い方法は 0（乗車時）または 1（降車時）です。",
            details={"field": "payment_method", "value": payment_method},
        )
    _validate_transfers(transfers)
    if len(currency) != 3:
        raise ValidationError(
            "通貨は ISO 4217 の 3 文字で指定してください。", details={"field": "currency_type"}
        )

    routes: list[Route] = []
    if route_pks:
        routes = list(
            session.scalars(
                select(Route).where(Route.dataset_id == dataset.id, Route.pk.in_(route_pks))
            ).all()
        )
        missing = set(route_pks) - {route.pk for route in routes}
        if missing:
            raise ValidationError(
                "指定された路線が見つかりません。",
                details={"field": "route_pks", "missing": sorted(missing)},
            )

    fare_id = fare_id_for(value, currency)

    # --- いまの運賃・規則を片付ける -------------------------------------------
    # **規則は必ず作り直す。** 古いゾーン規則が残ると、均一運賃のはずが
    # 「ゾーンの組だけ別料金」という状態になる
    existing_rules = session.scalars(
        select(FareRule).where(FareRule.dataset_id == dataset.id)
    ).all()
    removed_rules = len(existing_rules)
    for rule in existing_rules:
        session.delete(rule)

    existing_fares = session.scalars(
        select(FareAttribute).where(FareAttribute.dataset_id == dataset.id)
    ).all()
    fare = next((item for item in existing_fares if item.fare_id == fare_id), None)
    removed_fares = [item.fare_id for item in existing_fares if item is not fare]
    for item in existing_fares:
        if item is not fare:
            session.delete(item)

    session.flush()

    if fare is None:
        fare = FareAttribute(
            dataset_id=dataset.id,
            fare_id=fare_id,
            price=value,
            currency_type=currency,
            payment_method=payment_method,
            transfers=transfers,
            extra_fields={},
        )
        session.add(fare)
    else:
        fare.price = value
        fare.currency_type = currency
        fare.payment_method = payment_method
        fare.transfers = transfers
    session.flush()

    created_rules = 0
    for route in routes:
        session.add(
            FareRule(
                dataset_id=dataset.id,
                fare_pk=fare.pk,
                route_pk=route.pk,
                extra_fields={},
            )
        )
        created_rules += 1
    session.flush()

    counts = dict(dataset.row_counts or {})
    counts["fare_attributes"] = 1
    counts["fare_rules"] = created_rules
    dataset.row_counts = counts

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="fare_attributes",
        entity_id=fare.pk,
        entity_gtfs_id=fare.fare_id,
        summary=(
            f"均一運賃を設定（{value.normalize():f} {currency}"
            f" / 規則 {created_rules} 件 / 削除した運賃 {len(removed_fares)} 件"
            f" / 削除した規則 {removed_rules} 件）"
        ),
    )
    session.flush()

    return {
        "fare_id": fare.fare_id,
        "price": f"{value.normalize():f}",
        "currency_type": currency,
        "payment_method": payment_method,
        "transfers": transfers,
        "created_rules": created_rules,
        "removed_fares": removed_fares,
        "removed_rules": removed_rules,
    }


# =============================================================================
# ゾーン制
# =============================================================================
def _zone_labels(session: Session, dataset: Dataset, zone_ids: list[str]) -> dict[str, str]:
    """`zone_id` の表示名を解決する。

    **`zone_id` を画面に出しても分からない。** 停留所ごとのゾーン方式では
    `zone_id` = 停留所コードなので、`101_04` ではなく「黒部宇奈月温泉駅」を出す。
    一致しなければ（利用者が付けた名前や、複数停留所を束ねた任意の文字列）
    `zone_id` をそのまま使う。

    **解決はサーバで 1 回だけ行う。** 画面ごとに（地図・一覧・運賃表・確認）
    自前で解決すると、同じゾーンの見え方が画面によって食い違う。
    """
    if not zone_ids:
        return {}
    labels: dict[str, str] = {}
    for stop_id, stop_name in session.execute(
        select(Stop.stop_id, Stop.stop_name).where(
            Stop.dataset_id == dataset.id, Stop.stop_id.in_(zone_ids)
        )
    ).all():
        if stop_name:
            labels.setdefault(str(stop_id), str(stop_name))
    return labels


def zone_setup(
    session: Session, dataset: Dataset, *, route_pk: int | None = None
) -> dict[str, Any]:
    """ゾーンの一覧と、ゾーン間の運賃表を返す。

    **ゾーンは実体テーブルを持たない。** GTFS ではゾーンは `stops.zone_id` の
    文字列であり、定義ファイルが無い（`fare_rules.origin_id` がそれを指す）。
    ここは「停留所に付いている zone_id を集めたもの」をゾーン一覧として返す。

    `stops_without_zone` を必ず返す。**ゾーンの付いていない停留所は運賃が
    決まらない** ので、表を作る前に気付けるようにする。

    `route_pk` を渡すと、**その路線の停留所が使っているゾーンだけ**に絞る。
    複数路線がそれぞれ独自のゾーンを作ると、Dataset 全体では上限（40）を超えて
    表が出せなくなることがある（1 路線あたりは 20〜30 でも合計で超える）。
    路線で絞れば、その路線ぶんだけで上限を判定できるので、他の路線の事情で
    編集が止まらない。
    """
    if route_pk is not None:
        route_stops = route_zone_stops(session, dataset, route_pk=route_pk)["stops"]
        # **順路通りに並べる。** アルファベット順では紙の運賃表と対応が取れない
        # （見出しの並びが乗る順と食い違うと、隣同士か遠いのかが表から読めない）。
        # `route_stops` は既に停車順なので、ゾーンが最初に現れた順を採用する
        counts: dict[str, int] = {}
        first_seen: dict[str, int] = {}
        for stop in route_stops:
            zone_id = stop["zone_id"]
            if not zone_id:
                continue
            key = str(zone_id)
            counts[key] = counts.get(key, 0) + 1
            first_seen.setdefault(key, len(first_seen))
        zones: Sequence[tuple[str, int]] = sorted(
            counts.items(), key=lambda item: first_seen[item[0]]
        )
        without = sum(1 for stop in route_stops if not stop["zone_id"])
        rule_filter: tuple[ColumnElement[bool], ...] = (
            FareRule.dataset_id == dataset.id,
            FareRule.route_pk == route_pk,
        )
    else:
        zones = [
            (str(zone_id), count)
            for zone_id, count in session.execute(
                select(Stop.zone_id, func.count())
                .where(Stop.dataset_id == dataset.id, Stop.zone_id.isnot(None), Stop.zone_id != "")
                .group_by(Stop.zone_id)
                .order_by(Stop.zone_id)
            ).all()
        ]

        without = (
            session.scalar(
                select(func.count())
                .select_from(Stop)
                .where(
                    Stop.dataset_id == dataset.id,
                    or_(Stop.zone_id.is_(None), Stop.zone_id == ""),
                    # 親（駅）や乗り換え通路には運賃が付かない。**のりばだけを数える**
                    or_(Stop.location_type.is_(None), Stop.location_type == 0),
                )
            )
            or 0
        )
        rule_filter = (FareRule.dataset_id == dataset.id,)

    labels = _zone_labels(session, dataset, [str(row[0]) for row in zones])

    zone_rule_count = session.scalar(
        select(func.count())
        .select_from(FareRule)
        .where(*rule_filter, FareRule.origin_id.isnot(None))
    )

    # **規則を全部返さない。** 対キロ制のデータでは数万件あり、JSON にすると
    # 数 MB になる。表として編集できる規模のときだけ中身を返す。
    editable = len(zones) <= MATRIX_ZONE_LIMIT
    entries: list[dict[str, Any]] = []
    if editable:
        rules = session.execute(
            select(
                FareRule.origin_id,
                FareRule.destination_id,
                FareAttribute.price,
                FareAttribute.fare_id,
            )
            .join(FareAttribute, FareAttribute.pk == FareRule.fare_pk)
            .where(*rule_filter, FareRule.origin_id.isnot(None))
            .order_by(FareRule.origin_id, FareRule.destination_id)
        ).all()
        entries = [
            {
                "origin_id": row[0],
                "destination_id": row[1],
                # 運賃の確認は名前で見せる（「101_04 → 210_01」では読めない）
                "origin_label": labels.get(str(row[0]), str(row[0])),
                "destination_label": labels.get(str(row[1]), str(row[1])),
                "price": f"{Decimal(row[2]).normalize():f}",
                "fare_id": row[3],
            }
            for row in rules
        ]

    return {
        "route_pk": route_pk,
        "zones": [
            {
                "zone_id": row[0],
                # **`zone_id` を画面に出しても分からない。** 停留所ごとのゾーン方式では
                # `zone_id` = 停留所コードなので、停留所名を解決して返す（解決は
                # サーバで 1 回。画面ごとにやると地図・一覧・運賃表で表示が食い違う）
                "label": labels.get(str(row[0]), str(row[0])),
                "stop_count": int(row[1]),
            }
            for row in zones
        ],
        "zone_count": len(zones),
        "stops_without_zone": int(without or 0),
        "zone_rule_count": int(zone_rule_count or 0),
        # 表として扱える規模か（超えていれば画面は表を出さない）
        "matrix_editable": editable,
        "matrix_zone_limit": MATRIX_ZONE_LIMIT,
        "entries": entries,
    }


def _stops_for_zone_assignment(
    session: Session, dataset: Dataset, stop_pks: list[int], *, for_update: bool = False
) -> list[Stop]:
    if not stop_pks:
        raise ValidationError("停留所を選んでください。", details={"field": "stop_pks"})

    statement = select(Stop).where(Stop.dataset_id == dataset.id, Stop.pk.in_(stop_pks))
    if for_update:
        statement = statement.with_for_update()
    stops = list(session.scalars(statement).all())
    missing = set(stop_pks) - {stop.pk for stop in stops}
    if missing:
        raise ValidationError(
            "指定された停留所が見つかりません。",
            details={"field": "stop_pks", "missing": sorted(missing)},
        )
    return stops


def _replaced_zones(stops: list[Stop], value: str | None) -> list[dict[str, Any]]:
    """別のゾーンを上書きする停留所（要件16 の精神）。

    **路線ごとにゾーンを塗り分けていると食い違いが起きる。** GTFS では
    ゾーンは便や路線ではなく停留所に 1 つしか持てないため、別の路線の画面で
    既に別のゾーンを割り当てていた停留所を、ここで気付かず塗り替えてしまう
    ことがある（他の路線がその停留所を経由していても、この関数だけでは
    「どの路線が困るか」までは分からない — 呼び出し側が事前・事後の値を
    見せて判断できるよう、変更前の値を必ず返す）。
    """
    return [
        {
            "stop_id": stop.stop_id,
            "stop_name": stop.stop_name,
            "zone_id": stop.zone_id,
            "new_zone_id": value,
        }
        for stop in stops
        if stop.zone_id and stop.zone_id != value
    ]


def plan_assign_zone(
    session: Session,
    dataset: Dataset,
    *,
    zone_id: str | None,
    stop_pks: list[int],
) -> dict[str, Any]:
    """ゾーン割り当ての試算（適用しない / 要件16）。

    **上書き前に見せる。** 別の路線の画面で既に別のゾーンが入っている
    停留所を、画面は必ずこれで確認してから適用させる。
    """
    stops = _stops_for_zone_assignment(session, dataset, stop_pks)
    value = (zone_id or "").strip() or None
    return {
        "zone_id": value,
        "updated": len(stops),
        "replaced": _replaced_zones(stops, value),
    }


def assign_zone(
    session: Session,
    dataset: Dataset,
    *,
    zone_id: str | None,
    stop_pks: list[int],
    actor: User | None = None,
) -> dict[str, Any]:
    """選んだ停留所にゾーンを設定する（空文字・None で外す）。

    **1 停留所ずつ設定させない。** ゾーン制は「この一帯はゾーン A」という
    まとめ方であり、6,000 停留所のフィードで 1 行ずつ開かせる作業ではない。
    """
    dataset_service.ensure_editable(dataset)

    stops = _stops_for_zone_assignment(session, dataset, stop_pks, for_update=True)
    value = (zone_id or "").strip() or None
    replaced = _replaced_zones(stops, value)

    for stop in stops:
        stop.zone_id = value
        if actor is not None:
            stop.updated_by = actor.id
        stop.version += 1
    session.flush()

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="stops",
        entity_id=stops[0].pk,
        entity_gtfs_id=stops[0].stop_id,
        summary=(f"{len(stops)} 停留所のゾーンを " + (f"{value} に設定" if value else "解除")),
    )
    session.flush()

    return {"zone_id": value, "updated": len(stops), "replaced": replaced}


def _zone_entries(
    entries: list[dict[str, Any]], known_zones: set[str]
) -> dict[tuple[str, str], Decimal]:
    """入力を (出発ゾーン, 到着ゾーン) → 金額 に整える。

    **知らないゾーンは断る。** 綴り違いを通すと、どの停留所にも当たらない
    規則が静かに増える（Export には出るが運賃は引けない）。
    """
    parsed: dict[tuple[str, str], Decimal] = {}
    for item in entries:
        origin = str(item.get("origin_id") or "").strip()
        destination = str(item.get("destination_id") or "").strip()
        if not origin or not destination:
            raise ValidationError(
                "出発ゾーンと到着ゾーンを指定してください。",
                details={"field": "entries", "value": item},
            )
        for zone in (origin, destination):
            if zone not in known_zones:
                raise ValidationError(
                    f"ゾーン {zone} は停留所に設定されていません。",
                    details={"field": "entries", "zone_id": zone},
                )
        parsed[(origin, destination)] = _price(item.get("price"))
    if not parsed:
        raise ValidationError("運賃表が空です。", details={"field": "entries"})
    return parsed


def plan_zone_matrix(
    session: Session,
    dataset: Dataset,
    *,
    entries: list[dict[str, Any]],
    currency: str,
    route_pk: int | None = None,
) -> dict[str, Any]:
    """ゾーン運賃表を当てたときに何が起きるかを返す（適用はしない / 要件16）。

    `route_pk` を渡すと、**その路線に絞った** zone_setup で検証し、消える件数も
    その路線だけに絞って数える（`apply_zone_matrix` が実際にその路線の規則しか
    消さないため。省略時は Dataset 全体の入れ替えとして数える）。
    """
    setup = zone_setup(session, dataset, route_pk=route_pk)
    known = {zone["zone_id"] for zone in setup["zones"]}
    parsed = _zone_entries(entries, known)

    prices = sorted(set(parsed.values()))
    # **件数は必ず `zone_rule_count` から取る。** `entries` は表として扱える
    # 規模（`matrix_editable`）のときしか埋まらないため、`len(entries)` では
    # 上限を超えたデータで 0 と誤表示しうる
    existing_zone_rules = setup["zone_rule_count"]

    rule_filter = (
        (FareRule.dataset_id == dataset.id, FareRule.route_pk == route_pk)
        if route_pk is not None
        else (FareRule.dataset_id == dataset.id,)
    )
    other_rules = session.scalar(
        select(func.count()).select_from(FareRule).where(*rule_filter, FareRule.origin_id.is_(None))
    )
    # 路線で絞っているときは、この路線の規則しか消さないので他路線分は 0
    removed_route_zone_rules = (
        0
        if route_pk is not None
        else int(
            session.scalar(
                select(func.count())
                .select_from(FareRule)
                .where(
                    FareRule.dataset_id == dataset.id,
                    FareRule.origin_id.isnot(None),
                    FareRule.route_pk.isnot(None),
                )
            )
            or 0
        )
    )
    existing_fares = session.scalars(
        select(FareAttribute).where(FareAttribute.dataset_id == dataset.id)
    ).all()
    keep = {fare_id_for(price, currency) for price in prices}

    return {
        "pairs": len(parsed),
        "route_pk": route_pk,
        "fares": [
            {"fare_id": fare_id_for(price, currency), "price": f"{price.normalize():f}"}
            for price in prices
        ],
        "replaced_zone_rules": existing_zone_rules,
        # ゾーン以外の規則（路線ごとの均一運賃）も消える。**黙って消さない**
        "removed_other_rules": int(other_rules or 0),
        # 路線を指定して入れた運賃表（他路線ぶんのゾーン規則）も消える
        "removed_route_zone_rules": removed_route_zone_rules,
        "removed_fares": [item.fare_id for item in existing_fares if item.fare_id not in keep],
        "stops_without_zone": setup["stops_without_zone"],
    }


def apply_zone_matrix(
    session: Session,
    dataset: Dataset,
    *,
    entries: list[dict[str, Any]],
    currency: str = DEFAULT_CURRENCY,
    payment_method: int = PAYMENT_ON_BOARD,
    transfers: int | None = None,
    route_pk: int | None = None,
    actor: User | None = None,
) -> dict[str, Any]:
    """ゾーン間の運賃表を設定する。

    **金額ごとに 1 つの `fare_attributes`。** ゾーンの組ごとに ID を振ると、
    9 ゾーンで 81 行の運賃ができる（実際に必要なのは金額の種類ぶんだけ）。

    規則は**作り直す**。古い組が残ると、消したはずの区間に運賃が残る。

    `route_pk` を渡すと**その路線の規則だけ**を作り直し、書く規則にも
    `route_id` を入れる。**便によって経路が違い、同じゾーン組でも路線ごとに
    運賃が違う**場合はこれが要る（GTFS は `fare_rules.route_id` でそれを表す）。
    渡さないと全体の規則を作り直す（路線を区別しないゾーン制）。
    """
    dataset_service.ensure_editable(dataset)
    _validate_transfers(transfers)

    if payment_method not in (PAYMENT_ON_BOARD, PAYMENT_BEFORE_BOARDING):
        raise ValidationError(
            "支払い方法は 0（乗車時）または 1（降車時）です。",
            details={"field": "payment_method", "value": payment_method},
        )

    # **route_pk の存在確認を先にする。** `zone_setup` を route_pk 付きで呼ぶと
    # 内部で `route_zone_stops` が 404 を投げる。ここでは他の入力検証と同じ
    # ValidationError（422）に揃えるため、先に確認してから scope する
    if route_pk is not None:
        route = session.execute(
            select(Route).where(Route.pk == route_pk, Route.dataset_id == dataset.id)
        ).scalar_one_or_none()
        if route is None:
            raise ValidationError(
                "指定された路線が見つかりません。",
                details={"field": "route_pk", "value": route_pk},
            )

    # **その路線に絞った zone_setup で検証する。** Dataset 全体では 40 件を
    # 超えるデータでも、路線ごとなら上限内に収まることがある（複数路線が
    # それぞれ独自のゾーンを作った場合）。省略時は Dataset 全体のまま
    setup = zone_setup(session, dataset, route_pk=route_pk)
    known = {zone["zone_id"] for zone in setup["zones"]}
    parsed = _zone_entries(entries, known)
    prices = sorted(set(parsed.values()))

    # --- 規則を作り直す -------------------------------------------------------
    # **路線を指定したときは、その路線の規則だけを消す。** 全部消すと、路線ごとに
    # 運賃表を取り込む運用で 2 本目が 1 本目を消してしまう
    condition = [FareRule.dataset_id == dataset.id]
    if route_pk is not None:
        condition.append(FareRule.route_pk == route_pk)
    old_rules = session.scalars(select(FareRule).where(*condition)).all()
    removed_rules = len(old_rules)
    for rule in old_rules:
        session.delete(rule)
    session.flush()

    # --- 金額ごとの運賃を用意する（同じ金額は 1 行）---------------------------
    existing = {
        item.fare_id: item
        for item in session.scalars(
            select(FareAttribute).where(FareAttribute.dataset_id == dataset.id)
        ).all()
    }
    wanted: dict[Decimal, FareAttribute] = {}
    for price in prices:
        fare_id = fare_id_for(price, currency)
        fare = existing.get(fare_id)
        if fare is None:
            fare = FareAttribute(
                dataset_id=dataset.id,
                fare_id=fare_id,
                price=price,
                currency_type=currency,
                payment_method=payment_method,
                transfers=transfers,
                extra_fields={},
            )
            session.add(fare)
        else:
            fare.price = price
            fare.currency_type = currency
            fare.payment_method = payment_method
            fare.transfers = transfers
        wanted[price] = fare

    # **使われている運賃は消さない。** 路線ごとに書くようになったので、他の路線の
    # 規則が指している運賃を消すと、その路線の運賃が消える
    wanted_ids = {fare_id_for(price, currency) for price in prices}
    removed_fares: list[str] = []
    for fare_id, item in existing.items():
        if fare_id in wanted_ids:
            continue
        used = session.scalar(
            select(func.count()).select_from(FareRule).where(FareRule.fare_pk == item.pk)
        )
        if used:
            continue
        removed_fares.append(fare_id)
        session.delete(item)
    session.flush()

    for (origin, destination), price in parsed.items():
        session.add(
            FareRule(
                dataset_id=dataset.id,
                fare_pk=wanted[price].pk,
                route_pk=route_pk,
                origin_id=origin,
                destination_id=destination,
                extra_fields={},
            )
        )
    session.flush()

    counts = dict(dataset.row_counts or {})
    counts["fare_attributes"] = int(
        session.scalar(
            select(func.count())
            .select_from(FareAttribute)
            .where(FareAttribute.dataset_id == dataset.id)
        )
        or 0
    )
    counts["fare_rules"] = int(
        session.scalar(
            select(func.count()).select_from(FareRule).where(FareRule.dataset_id == dataset.id)
        )
        or 0
    )
    dataset.row_counts = counts

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="fare_rules",
        entity_id=None,
        entity_gtfs_id=None,
        summary=(
            f"ゾーン運賃表を設定（{len(parsed)} 組 / 金額 {len(wanted)} 種"
            + (f" / 路線 {route_pk}" if route_pk is not None else " / 路線指定なし")
            + f" / 消した規則 {removed_rules} 件 / 消した運賃 {len(removed_fares)} 件）"
        ),
    )
    session.flush()

    return {
        "pairs": len(parsed),
        "route_pk": route_pk,
        "fares": [
            {"fare_id": item.fare_id, "price": f"{Decimal(item.price).normalize():f}"}
            for item in wanted.values()
        ],
        "removed_rules": removed_rules,
        "removed_fares": removed_fares,
        "stops_without_zone": setup["stops_without_zone"],
    }


def rename_zone(
    session: Session,
    dataset: Dataset,
    *,
    from_zone_id: str,
    to_zone_id: str,
    actor: User | None = None,
) -> dict[str, Any]:
    """ゾーンの名前を変える（停留所と運賃規則を一緒に直す）。

    **規則も直す。** `stops.zone_id` だけ変えると、`fare_rules` の origin/destination
    が古い名前を指したままになり、運賃が引けなくなる（Export には出るので気付きにくい）。
    """
    dataset_service.ensure_editable(dataset)

    source = (from_zone_id or "").strip()
    target = (to_zone_id or "").strip()
    if not source or not target:
        raise ValidationError(
            "変更前と変更後のゾーン名を指定してください。", details={"field": "to_zone_id"}
        )
    if source == target:
        raise ValidationError("同じ名前です。", details={"field": "to_zone_id"})

    stops = list(
        session.scalars(
            select(Stop).where(Stop.dataset_id == dataset.id, Stop.zone_id == source)
        ).all()
    )
    if not stops:
        raise ValidationError(
            f"ゾーン {source} は停留所に設定されていません。",
            details={"field": "from_zone_id", "zone_id": source},
        )

    for stop in stops:
        stop.zone_id = target
        stop.version += 1
        if actor is not None:
            stop.updated_by = actor.id

    rules = list(
        session.scalars(
            select(FareRule).where(
                FareRule.dataset_id == dataset.id,
                or_(FareRule.origin_id == source, FareRule.destination_id == source),
            )
        ).all()
    )
    for rule in rules:
        if rule.origin_id == source:
            rule.origin_id = target
        if rule.destination_id == source:
            rule.destination_id = target
    session.flush()

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="stops",
        entity_id=stops[0].pk,
        entity_gtfs_id=stops[0].stop_id,
        summary=(
            f"ゾーン {source} を {target} に改名（停留所 {len(stops)} 件 / 規則 {len(rules)} 件）"
        ),
    )
    session.flush()

    return {"from_zone_id": source, "to_zone_id": target, "stops": len(stops), "rules": len(rules)}


def delete_zone(
    session: Session,
    dataset: Dataset,
    *,
    zone_id: str,
    remove_rules: bool = False,
    actor: User | None = None,
) -> dict[str, Any]:
    """ゾーンを消す（停留所から外す）。

    **規則が残っているときは断る**（要件16）。ゾーンを外しただけでは
    `fare_rules` にその名前が残り、どの停留所にも当たらない規則になる。
    消すなら `remove_rules=True` と言わせる。
    """
    dataset_service.ensure_editable(dataset)

    target = (zone_id or "").strip()
    if not target:
        raise ValidationError("ゾーン名を指定してください。", details={"field": "zone_id"})

    stops = list(
        session.scalars(
            select(Stop).where(Stop.dataset_id == dataset.id, Stop.zone_id == target)
        ).all()
    )
    rules = list(
        session.scalars(
            select(FareRule).where(
                FareRule.dataset_id == dataset.id,
                or_(FareRule.origin_id == target, FareRule.destination_id == target),
            )
        ).all()
    )

    if rules and not remove_rules:
        raise ConflictError(
            f"ゾーン {target} を使っている運賃規則が {len(rules)} 件あります。",
            code="ZONE_IN_USE",
            details={"zone_id": target, "rules": len(rules), "stops": len(stops)},
        )

    for rule in rules:
        session.delete(rule)
    for stop in stops:
        stop.zone_id = None
        stop.version += 1
        if actor is not None:
            stop.updated_by = actor.id
    if rules:
        counts = dict(dataset.row_counts or {})
        counts["fare_rules"] = max(0, int(counts.get("fare_rules", 0)) - len(rules))
        dataset.row_counts = counts
    session.flush()

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="stops",
        entity_id=stops[0].pk if stops else None,
        entity_gtfs_id=stops[0].stop_id if stops else None,
        summary=f"ゾーン {target} を削除（停留所 {len(stops)} 件 / 規則 {len(rules)} 件）",
    )
    session.flush()

    return {"zone_id": target, "stops": len(stops), "removed_rules": len(rules)}


def route_zone_stops(session: Session, dataset: Dataset, *, route_pk: int) -> dict[str, Any]:
    """路線の停留所を**停車順**に返す（ゾーンを付ける作業の単位）。

    **並び順が停車順でないと使えない。** ゾーンは路線に沿って連続するので、
    「ここから〜ここまで」で挟んで選ぶ。pk 順や名前順で並べると、挟んだ範囲が
    路線の途中で飛ぶ。

    順番は**その路線の全便での最小 `stop_sequence`** で決める。行きと帰り・
    経由違いで便ごとに順序が違うため、代表の 1 便だけを見ると他の便にしか
    現れない停留所が落ちる。
    """
    route = session.execute(
        select(Route).where(Route.pk == route_pk, Route.dataset_id == dataset.id)
    ).scalar_one_or_none()
    if route is None:
        raise NotFoundError("Route が見つかりません。", details={"route_pk": route_pk})

    rows = session.execute(
        select(
            Stop.pk,
            Stop.stop_id,
            Stop.stop_name,
            Stop.zone_id,
            Stop.stop_lat,
            Stop.stop_lon,
            func.min(StopTime.stop_sequence).label("sequence"),
            func.count(func.distinct(Trip.pk)).label("trip_count"),
        )
        .select_from(StopTime)
        .join(Trip, Trip.pk == StopTime.trip_pk)
        .join(Stop, Stop.pk == StopTime.stop_pk)
        .where(Trip.route_pk == route_pk, Trip.dataset_id == dataset.id)
        .group_by(Stop.pk, Stop.stop_id, Stop.stop_name, Stop.zone_id, Stop.stop_lat, Stop.stop_lon)
        .order_by(func.min(StopTime.stop_sequence), Stop.stop_id)
    ).all()

    labels = _zone_labels(session, dataset, [str(row[3]) for row in rows if row[3]])

    return {
        "route": {
            "pk": route.pk,
            "route_id": route.route_id,
            "name": route.route_long_name or route.route_short_name or route.route_id,
        },
        "stops": [
            {
                "pk": int(row[0]),
                "stop_id": row[1],
                "stop_name": row[2],
                "zone_id": row[3],
                # `zone_id` が停留所コードなら停留所名（route-stops 一覧が
                # 生の zone_id を出すと、対キロ制で振られたコードが見える）
                "zone_label": labels.get(str(row[3]), str(row[3])) if row[3] else None,
                "stop_lat": float(row[4]) if row[4] is not None else None,
                "stop_lon": float(row[5]) if row[5] is not None else None,
                "sequence": int(row[6]),
                "trip_count": int(row[7]),
            }
            for row in rows
        ],
    }


# 距離の単位 → メートルへの係数。`shapes.dist_unit` の値と対応する
# （設計書 H-4 / `shape_edit_service.recalc_shape_dist` と同じ表）。
# "unknown" は含めない — 誤った単位で 1,000 倍ずれた距離を計算するより、
# 単位が分かる別の手段（幾何そのもの）へ回すほうが安全
_DIST_UNIT_TO_METERS = {"m": 1.0, "km": 1000.0, "mi": 1609.344, "ft": 0.3048}


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """2 点間の直線距離（測地距離）。単位に依存しない幾何演算だけで求める。"""
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return radius * 2 * math.asin(math.sqrt(a))


def route_stop_distances_m(session: Session, dataset: Dataset, *, route_pk: int) -> dict[str, Any]:
    """路線の「乗れる組」ごとの乗車距離（メートル）を返す（対キロ制の距離帯生成の元）。

    **道なりの距離を優先し、無ければ直線距離で近似する。**

      1. その路線で最も停留所数の多い便（代表便）を選ぶ。**代表便の Shape 上で
         各停留所の位置**（`stop_times.shape_dist_traveled` を `shapes.dist_unit`
         でメートルに正規化。無ければ `ST_LineLocatePoint` × Shape の全長）を求め、
         両方の停留所がその便に含まれる組は**位置の差**を距離にする。
      2. 代表便に無い停留所を含む組、または Shape が無い路線は、**停留所間の
         直線距離**で近似する（`approximate: true` を付けて区別する）。

    **循環路線の注意。** 位置は代表便の中での 1 本の道なり座標であり、循環の
    「一周側」を通る組は、実際の乗車経路とは違う直線的な差になりうる。
    そこは直線距離と同じ扱い（近似）で構わない — 対キロ制は元々「概ねの距離で
    区分を決める」運用であり、要点は「一周乗っても同一ゾーンの最安運賃になる」
    というゾーン制特有の問題（要件のきっかけになった事例）を避けることにある。
    """
    route = session.execute(
        select(Route).where(Route.pk == route_pk, Route.dataset_id == dataset.id)
    ).scalar_one_or_none()
    if route is None:
        raise NotFoundError("Route が見つかりません。", details={"route_pk": route_pk})

    route_stops = route_zone_stops(session, dataset, route_pk=route_pk)["stops"]
    order = {str(stop["stop_id"]): int(stop["sequence"]) for stop in route_stops}
    coords = {
        str(stop["stop_id"]): (stop["stop_lat"], stop["stop_lon"])
        for stop in route_stops
        if stop["stop_lat"] is not None and stop["stop_lon"] is not None
    }

    # --- 代表便を選ぶ（停留所数が最も多い便）------------------------------------
    representative_trip = session.execute(
        select(Trip.pk)
        .join(StopTime, StopTime.trip_pk == Trip.pk)
        .where(Trip.route_pk == route_pk, Trip.dataset_id == dataset.id)
        .group_by(Trip.pk)
        .order_by(func.count(StopTime.pk).desc())
        .limit(1)
    ).scalar_one_or_none()

    position_m: dict[str, float] = {}
    if representative_trip is not None:
        rows = session.execute(
            select(
                Stop.stop_id,
                StopTime.shape_dist_traveled,
                Shape.dist_unit,
                Shape.total_distance_m,
                func.ST_LineLocatePoint(Shape.geom, Stop.geom).label("fraction"),
            )
            .select_from(StopTime)
            .join(Stop, Stop.pk == StopTime.stop_pk)
            .outerjoin(Trip, Trip.pk == StopTime.trip_pk)
            .outerjoin(Shape, Shape.pk == Trip.shape_pk)
            .where(StopTime.trip_pk == representative_trip)
            .order_by(StopTime.stop_sequence)
        ).all()

        for stop_id, shape_dist, dist_unit, total_distance_m, fraction in rows:
            divisor = _DIST_UNIT_TO_METERS.get(str(dist_unit)) if dist_unit else None
            if shape_dist is not None and divisor is not None:
                position_m[str(stop_id)] = float(shape_dist) * divisor
            elif fraction is not None and total_distance_m is not None:
                position_m[str(stop_id)] = float(fraction) * float(total_distance_m)
            # どちらも無ければ、この停留所は代表便の位置を持てない
            # （直線距離のフォールバックに回す）

    # --- 「乗れる組」ごとに距離を求める -----------------------------------------
    stop_ids = sorted(order, key=lambda stop_id: order[stop_id])
    pairs: dict[tuple[str, str], dict[str, Any]] = {}
    any_approximate = False
    for i, origin in enumerate(stop_ids):
        for destination in stop_ids[i + 1 :]:
            if origin in position_m and destination in position_m:
                distance = abs(position_m[destination] - position_m[origin])
                approximate = False
            elif origin in coords and destination in coords:
                distance = _haversine_m(*coords[origin], *coords[destination])
                approximate = True
            else:
                # 座標も持たない停留所（位置未設定）は距離を出せない
                continue
            any_approximate = any_approximate or approximate
            pairs[(origin, destination)] = {"distance_m": distance, "approximate": approximate}

    return {
        "route": {"pk": route.pk, "route_id": route.route_id},
        "has_shape_distance": bool(position_m),
        "any_approximate": any_approximate,
        "pairs": pairs,
    }


def clear_all_zones(
    session: Session,
    dataset: Dataset,
    *,
    remove_rules: bool = False,
    actor: User | None = None,
) -> dict[str, Any]:
    """すべての停留所からゾーンを外す（ゾーン制をやり直すため）。

    **取り込んだデータは停留所ごとにゾーンが振られていることが多い。** 対キロ制の
    フィードは `stops.zone_id` に停留所コードを入れて区間ごとの運賃を持つため、
    そのままだとゾーンが数百〜千件になり、ゾーン制の表にならない。数件のゾーンへ
    まとめ直すには、まず白紙に戻せる必要がある。

    **規則が残っているときは断る**（要件16）。ゾーンを外しただけでは
    `fare_rules` に名前が残り、どの停留所にも当たらない規則になる。
    """
    dataset_service.ensure_editable(dataset)

    stops = list(
        session.scalars(
            select(Stop).where(
                Stop.dataset_id == dataset.id,
                Stop.zone_id.isnot(None),
                Stop.zone_id != "",
            )
        ).all()
    )
    rules = list(
        session.scalars(
            select(FareRule).where(
                FareRule.dataset_id == dataset.id, FareRule.origin_id.isnot(None)
            )
        ).all()
    )

    if rules and not remove_rules:
        raise ConflictError(
            f"ゾーンを使っている運賃規則が {len(rules)} 件あります。",
            code="ZONE_IN_USE",
            details={"rules": len(rules), "stops": len(stops)},
        )

    for rule in rules:
        session.delete(rule)
    for stop in stops:
        stop.zone_id = None
        stop.version += 1
        if actor is not None:
            stop.updated_by = actor.id
    if rules:
        counts = dict(dataset.row_counts or {})
        counts["fare_rules"] = max(0, int(counts.get("fare_rules", 0)) - len(rules))
        dataset.row_counts = counts
    session.flush()

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="stops",
        entity_id=stops[0].pk if stops else None,
        entity_gtfs_id=stops[0].stop_id if stops else None,
        summary=f"ゾーンを全解除（停留所 {len(stops)} 件 / 規則 {len(rules)} 件）",
    )
    session.flush()

    return {"stops": len(stops), "removed_rules": len(rules)}


def route_fares(session: Session, dataset: Dataset, *, route_pk: int) -> dict[str, Any]:
    """この路線の運賃を、停留所名の組として一覧で返す（要件19 の系 / UI 設計 13-4）。

    **確認は運賃で見せる。** ゾーン制の設定は `zone_id`（内部の値。停留所ごとの
    ゾーン方式では停留所コードそのもの）の組で保存されるが、利用者が確かめたいのは
    「黒部宇奈月温泉駅 → 寺坪はいくらか」であって、その内部値ではない。

    並びは**停車順**にする。紙の運賃表と同じ順で読めるようにするため
    （`route_zone_stops` の順序をそのまま使う）。

    **返す組は「乗れる組」（停車順で先→後）だけ。** 循環路線の実データで、
    「終点へ戻る組」だけに運賃が入り、途中どうしの逆走には運賃が無い、という
    組み方が見つかっている（そこを直接逆走する乗り方が無いため）。ここで外れた
    組は `fare_rules` からは消えていない — ゾーン間の運賃表（`/fares/zones`）
    や GTFS Export には残ったまま、この一覧（利用者向けの運賃確認）にだけ出さない。
    `missing_pairs` の定義（`_apply_per_stop` と同じ、停車順で先→後）と揃える。
    """
    route = session.execute(
        select(Route).where(Route.pk == route_pk, Route.dataset_id == dataset.id)
    ).scalar_one_or_none()
    if route is None:
        raise NotFoundError("Route が見つかりません。", details={"route_pk": route_pk})

    # 停車順で読めるようにする（紙の運賃表と同じ順）。「乗れる組」の判定にも使う
    route_stops = route_zone_stops(session, dataset, route_pk=route_pk)["stops"]
    stop_order = {str(stop["stop_id"]): int(stop["sequence"]) for stop in route_stops}

    rows = session.execute(
        select(
            FareRule.origin_id,
            FareRule.destination_id,
            FareAttribute.price,
            FareAttribute.fare_id,
        )
        .join(FareAttribute, FareAttribute.pk == FareRule.fare_pk)
        .where(FareRule.dataset_id == dataset.id, FareRule.route_pk == route_pk)
    ).all()
    rows = [
        row
        for row in rows
        if row[0]
        and row[1]
        and str(row[0]) in stop_order
        and str(row[1]) in stop_order
        and stop_order[str(row[0])] < stop_order[str(row[1])]
    ]

    total = len(rows)
    truncated = total > ROUTE_FARE_LIST_LIMIT
    rows = rows[:ROUTE_FARE_LIST_LIMIT]

    zone_ids = {str(row[0]) for row in rows if row[0]} | {str(row[1]) for row in rows if row[1]}
    labels = _zone_labels(session, dataset, list(zone_ids))

    def sort_key(row: Any) -> tuple[int, int]:
        return (stop_order.get(str(row[0]), 10**9), stop_order.get(str(row[1]), 10**9))

    rows = sorted(rows, key=sort_key)

    # **運賃が引けない組を数える。** 「乗れる組」は停車順で先→後の全ペア
    # （`_apply_per_stop` と同じ定義）。そのうち運賃が入っているものを引いた
    # 残りが抜け。件数だけを見て「あと何組残っているか」が分かるようにする。
    stop_ids = [str(stop["stop_id"]) for stop in route_stops]
    reachable_pairs = len(stop_ids) * (len(stop_ids) - 1) // 2
    covered_pairs = {(str(row[0]), str(row[1])) for row in rows}
    missing_pairs = max(reachable_pairs - len(covered_pairs), 0)

    return {
        "route": {
            "pk": route.pk,
            "route_id": route.route_id,
            "name": route.route_long_name or route.route_short_name or route.route_id,
        },
        "total": total,
        "truncated": truncated,
        "limit": ROUTE_FARE_LIST_LIMIT,
        "reachable_pairs": reachable_pairs,
        "missing_pairs": missing_pairs,
        "entries": [
            {
                "origin_id": row[0],
                "destination_id": row[1],
                "origin_label": labels.get(str(row[0]), str(row[0])) if row[0] else None,
                "destination_label": labels.get(str(row[1]), str(row[1])) if row[1] else None,
                "price": f"{Decimal(row[2]).normalize():f}",
                "fare_id": row[3],
            }
            for row in rows
        ],
    }
