"""対キロ制（距離帯）の運賃表を作る（UI 設計 13-3）。

**対キロ制とゾーン制は別物ではなく、ゾーンが細かいか粗いかの違い。** ここでは
停留所ごとに 1 ゾーンを作り、距離帯（区分）ごとの金額をゾーン運賃表として書く。
書き込みは `fare_service` に任せる。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, cast

from sqlalchemy.orm import Session

from app.errors import ValidationError
from app.gtfs.numeric import MAX_CURRENCY_AMOUNT, is_valid_currency_amount
from app.models.dataset import Dataset
from app.models.user import User
from app.services import fare_service

# 対キロ制の距離帯（区分）の上限件数。実物の対キロ表でもこれより細かく
# 分けることはまず無い
MAX_DISTANCE_BANDS = 200


def _band_price(value: Any) -> Decimal:
    """距離帯の金額を Decimal にする（`fare_service._price` と同じ検証）。"""
    try:
        price = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError(
            "金額は数値で指定してください。", details={"field": "bands", "value": value}
        ) from exc
    if not price.is_finite():
        raise ValidationError(
            "金額は有限の数値で指定してください。", details={"field": "bands", "value": value}
        )
    if price < 0:
        raise ValidationError("金額は 0 以上で指定してください。", details={"field": "bands"})
    if not is_valid_currency_amount(price):
        raise ValidationError(
            f"金額は {MAX_CURRENCY_AMOUNT} 未満で指定してください。",
            details={"field": "bands", "value": value},
        )
    return price


def _parse_distance_bands(bands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """距離帯の入力を検証し、距離の昇順・メートル単位に整える。

    **区分は距離の昇順で、0 より大きくなければならない。** 昇順でないと
    「この距離はどの区分か」が一意に決まらない。
    """
    if not bands:
        raise ValidationError("距離帯を 1 つ以上指定してください。", details={"field": "bands"})
    if len(bands) > MAX_DISTANCE_BANDS:
        raise ValidationError(
            f"距離帯が多すぎます（{MAX_DISTANCE_BANDS} まで）。",
            details={"field": "bands", "count": len(bands)},
        )

    parsed: list[dict[str, Any]] = []
    previous_km = 0.0
    for index, item in enumerate(bands):
        raw_km = item.get("max_km")
        try:
            max_km = float(str(raw_km))
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                "距離は数値（km）で指定してください。",
                details={"field": "bands", "index": index, "value": raw_km},
            ) from exc
        if not (max_km > previous_km):
            raise ValidationError(
                "距離帯は距離の昇順で、0 より大きくしてください。",
                details={"field": "bands", "index": index, "value": max_km},
            )
        parsed.append(
            {"max_km": max_km, "max_m": max_km * 1000.0, "price": _band_price(item.get("price"))}
        )
        previous_km = max_km
    return parsed


def _price_for_distance(distance_m: float, bands: list[dict[str, Any]]) -> Decimal:
    """距離に対応する区分の金額。

    **最後の区分を超えた距離は、最後の区分の金額を使う。** 対キロ制の区分は
    「路線の最長区間まで」を必ず覆う必要はなく、事業者は分かっている範囲だけを
    区切り、それより遠い区間は最遠区分の金額のままにするのが実運用である。
    """
    for band in bands:
        if distance_m <= band["max_m"]:
            return cast(Decimal, band["price"])
    return cast(Decimal, bands[-1]["price"])


def _distance_band_entries(
    session: Session, dataset: Dataset, *, route_pk: int, bands: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    parsed_bands = _parse_distance_bands(bands)
    distances = fare_service.route_stop_distances_m(session, dataset, route_pk=route_pk)

    entries = [
        {
            "origin_id": origin,
            "destination_id": destination,
            "price": f"{_price_for_distance(info['distance_m'], parsed_bands).normalize():f}",
            "distance_m": round(info["distance_m"]),
            "approximate": info["approximate"],
        }
        for (origin, destination), info in distances["pairs"].items()
    ]
    if not entries:
        raise ValidationError(
            "この路線には距離を計算できる組がありません。",
            details={"field": "route_pk", "value": route_pk},
        )
    return entries, distances


def preview_distance_bands(
    session: Session, dataset: Dataset, *, route_pk: int, bands: list[dict[str, Any]]
) -> dict[str, Any]:
    """距離帯（対キロ制）から運賃表を作る（適用しない）。

    距離は `fare_service.route_stop_distances_m` が返す「乗れる組」ごとの乗車
    距離（Shape 優先・無ければ直線距離で近似）に区分を当てて求める。
    """
    entries, distances = _distance_band_entries(session, dataset, route_pk=route_pk, bands=bands)
    prices = sorted({Decimal(entry["price"]) for entry in entries})
    # **一覧は上限を超えたら出さない**（UI 設計 13-4）。件数と概算の有無だけ返す
    truncated = len(entries) > fare_service.ROUTE_FARE_LIST_LIMIT

    return {
        "route": distances["route"],
        "pairs": len(entries),
        "prices": [f"{price.normalize():f}" for price in prices],
        "max_distance_m": max(round(info["distance_m"]) for info in distances["pairs"].values()),
        "has_shape_distance": distances["has_shape_distance"],
        "any_approximate": distances["any_approximate"],
        "truncated": truncated,
        "entries": entries[: fare_service.ROUTE_FARE_LIST_LIMIT],
    }


def apply_distance_bands(
    session: Session,
    dataset: Dataset,
    *,
    route_pk: int,
    bands: list[dict[str, Any]],
    currency: str = fare_service.DEFAULT_CURRENCY,
    payment_method: int = fare_service.PAYMENT_ON_BOARD,
    transfers: int | None = None,
    actor: User | None = None,
) -> dict[str, Any]:
    """距離帯（対キロ制）から運賃を設定する（ゾーンの割り当て → ゾーン運賃表）。

    停留所ごとにゾーンを作る点は貼り付け表の `per_stop` と同じ考え方。見出しの
    展開が要らない分、`route_stop_distances_m` が返す「乗れる組」をそのまま
    運賃の組として使う。
    """
    fare_service._validate_transfers(transfers)
    entries, distances = _distance_band_entries(session, dataset, route_pk=route_pk, bands=bands)

    route_stops = fare_service.route_zone_stops(session, dataset, route_pk=route_pk)["stops"]
    assigned = 0
    for stop in route_stops:
        result = fare_service.assign_zone(
            session, dataset, zone_id=stop["stop_id"], stop_pks=[stop["pk"]], actor=actor
        )
        assigned += int(result["updated"])

    applied = fare_service.apply_zone_matrix(
        session,
        dataset,
        entries=entries,
        currency=currency,
        payment_method=payment_method,
        transfers=transfers,
        route_pk=route_pk,
        actor=actor,
    )

    return {
        "route": distances["route"],
        "mode": "distance_band",
        "assigned_stops": assigned,
        "pairs": applied["pairs"],
        "fares": applied["fares"],
        "removed_rules": applied["removed_rules"],
        "has_shape_distance": distances["has_shape_distance"],
        "any_approximate": distances["any_approximate"],
    }


__all__ = ["MAX_DISTANCE_BANDS", "apply_distance_bands", "preview_distance_bands"]
