"""運賃の設定（方式ごとの入力 / API 設計 10章 / UI 設計 13章）。

汎用のテーブル API（`/api/datasets/{ds}/fare-attributes` など）とは別に置く。
**方式ごとの操作を 1 つの単位で受ける**ため — 均一運賃は「1 行作って古い規則を
消す」までが 1 つの操作であり、順番に叩かせると途中で止まった状態が生まれる。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field

from app.api.deps import CurrentAuth, DbSession, RequireDatasetAccess, RequireDatasetEditGtfs
from app.services import fare_distance_service, fare_excel_service, fare_service

router = APIRouter(prefix="/api/datasets", tags=["fares"])

EXCEL_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class FlatFareRequest(BaseModel):
    """均一運賃の設定。"""

    price: str | float | int = Field(description="金額（例: 200）。文字列でも受ける")
    currency_type: str = Field(default=fare_service.DEFAULT_CURRENCY, min_length=3, max_length=3)
    payment_method: int = Field(
        default=fare_service.PAYMENT_ON_BOARD, ge=0, le=1, description="0=乗車時 / 1=降車時"
    )
    transfers: int | None = Field(
        default=None,
        ge=0,
        le=2,
        description="乗換回数（0〜2）。**未指定は無制限**（0 と区別する）",
    )
    route_pks: list[int] | None = Field(
        default=None,
        description=(
            "適用する路線。**省略すると規則を作らない**（GTFS では規則が無い運賃は"
            "全便に適用される = 均一運賃の素直な表現）"
        ),
    )
    dry_run: bool = Field(
        default=False, description="**何が消えるかだけ返す**（適用しない / 要件16）"
    )


@router.get(
    "/{dataset_id}/fares/summary",
    summary="運賃設定の要約（どの方式に見えるか）",
    description=(
        "**方式は宣言ではなく形から読む。** GTFS に「この feed は均一運賃」と書く欄は"
        "無く、`fare_rules` の形（規則が無い / ゾーンを指す / 路線を指す）で決まる。"
        "画面はこの推定を出発点にする。"
    ),
)
def get_summary(dataset: RequireDatasetAccess, db: DbSession) -> dict[str, Any]:
    return fare_service.summary(db, dataset)


@router.put(
    "/{dataset_id}/fares/flat",
    summary="均一運賃に設定",
    description=(
        "**1 つの操作にする。** 運賃を 1 行にし、いまある規則を作り直す"
        "（古いゾーン規則が残ると、均一運賃のはずが「ゾーンの組だけ別料金」になる）。\n\n"
        "`dry_run: true` で**消えるものを先に返す**（適用しない）。画面は必ずこれを"
        "見せてから確定させる（要件16）。"
    ),
    responses={
        409: {"description": "DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR（金額・支払い方法・路線の指定が不正）"},
    },
)
def put_flat_fare(
    payload: FlatFareRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    if payload.dry_run:
        return fare_service.plan_flat(
            db,
            dataset,
            price=payload.price,
            currency=payload.currency_type,
            payment_method=payload.payment_method,
            transfers=payload.transfers,
            route_pks=payload.route_pks,
        )

    return fare_service.apply_flat(
        db,
        dataset,
        price=payload.price,
        currency=payload.currency_type,
        payment_method=payload.payment_method,
        transfers=payload.transfers,
        route_pks=payload.route_pks,
        actor=auth.user,
    )


class ZoneAssignRequest(BaseModel):
    """停留所へのゾーン割り当て。"""

    zone_id: str | None = Field(
        default=None, max_length=255, description="**空・未指定でゾーンを外す**"
    )
    stop_pks: list[int] = Field(min_length=1, description="対象の停留所（内部 pk）")
    dry_run: bool = Field(
        default=False,
        description=(
            "**別のゾーンを上書きする停留所だけ先に返す**（適用しない / 要件16）。"
            "GTFS はゾーンを停留所に 1 つしか持てないため、別の路線の画面で既に"
            "別のゾーンを割り当てていた停留所を、気付かず塗り替える恐れがある。"
        ),
    )


class ZoneMatrixEntry(BaseModel):
    origin_id: str = Field(min_length=1, description="出発ゾーン")
    destination_id: str = Field(min_length=1, description="到着ゾーン")
    price: str | float | int = Field(description="金額")


class ZoneMatrixRequest(BaseModel):
    """ゾーン間の運賃表。

    **組を明示で受ける。** 「A→B と B→A は同額」のような対称の扱いは画面が
    決める（片方向だけ違う運賃の路線が実在する）。サーバは受けた組をそのまま書く。
    """

    entries: list[ZoneMatrixEntry] = Field(min_length=1)
    currency_type: str = Field(default=fare_service.DEFAULT_CURRENCY, min_length=3, max_length=3)
    payment_method: int = Field(default=fare_service.PAYMENT_ON_BOARD, ge=0, le=1)
    transfers: int | None = Field(default=None, ge=0, le=2)
    route_pk: int | None = Field(
        default=None,
        description=(
            "この路線の規則として書く（`fare_rules.route_id`）。**消すのもその路線の"
            "規則だけ。** 路線ごとに運賃表を入れる運用で、2 本目が 1 本目を消さない"
            "ようにするため。省略すると全体の規則を作り直す"
        ),
    )
    dry_run: bool = Field(default=False, description="**何が消えるかだけ返す**（要件16）")


@router.get(
    "/{dataset_id}/fares/zones",
    summary="ゾーンの一覧とゾーン間の運賃表",
    description=(
        "**ゾーンは実体テーブルを持たない。** GTFS ではゾーンは `stops.zone_id` の"
        "文字列で、定義ファイルが無い。停留所に付いている値を集めて一覧にする。 "
        "`stops_without_zone` は**ゾーンの付いていないのりばの数**。運賃が決まらない"
        "停留所なので、表を作る前に気付けるように返す。\n\n"
        "`route_pk` を渡すと、**その路線の停留所が使っているゾーンだけ**に絞る。"
        "複数路線がそれぞれ独自のゾーンを作ると、Dataset 全体では上限（40）を超えて"
        "表が出せなくなることがある。路線で絞れば、その路線ぶんだけで上限を判定できる。"
    ),
)
def get_zones(
    dataset: RequireDatasetAccess,
    db: DbSession,
    route_pk: int | None = Query(default=None, description="この路線に絞る（内部 pk）"),
) -> dict[str, Any]:
    return fare_service.zone_setup(db, dataset, route_pk=route_pk)


@router.put(
    "/{dataset_id}/fares/zones/assign",
    summary="停留所にゾーンを設定（まとめて）",
    description=(
        "**1 停留所ずつ設定させない。** ゾーン制は「この一帯はゾーン A」という"
        "まとめ方であり、6,000 停留所のフィードで 1 行ずつ開かせる作業ではない。\n\n"
        "`dry_run: true` で、別のゾーンを上書きする停留所（変更前後の値つき）だけ"
        "先に返す（適用しない）。画面は複数路線が同じ停留所を共有しうることを"
        "踏まえ、上書きが起きる場合は必ずこれを見せてから確定させる（要件16）。"
    ),
    responses={409: {"description": "DATASET_READONLY"}},
)
def assign_zone(
    payload: ZoneAssignRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    if payload.dry_run:
        return fare_service.plan_assign_zone(
            db, dataset, zone_id=payload.zone_id, stop_pks=payload.stop_pks
        )

    return fare_service.assign_zone(
        db, dataset, zone_id=payload.zone_id, stop_pks=payload.stop_pks, actor=auth.user
    )


@router.put(
    "/{dataset_id}/fares/zones/matrix",
    summary="ゾーン間の運賃表を設定",
    description=(
        "**金額ごとに 1 つの `fare_attributes`。** ゾーンの組ごとに ID を振ると、"
        "9 ゾーンで 81 行の運賃ができる（必要なのは金額の種類ぶんだけ）。 "
        "規則は作り直す（古い組が残ると、消したはずの区間に運賃が残る）。"
        "`dry_run: true` で消えるものを先に返す。"
    ),
    responses={
        409: {"description": "DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR（未設定のゾーン・金額が不正・空の表）"},
    },
)
def put_zone_matrix(
    payload: ZoneMatrixRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    entries = [item.model_dump() for item in payload.entries]

    if payload.dry_run:
        return fare_service.plan_zone_matrix(
            db,
            dataset,
            entries=entries,
            currency=payload.currency_type,
            route_pk=payload.route_pk,
        )

    return fare_service.apply_zone_matrix(
        db,
        dataset,
        entries=entries,
        currency=payload.currency_type,
        payment_method=payload.payment_method,
        transfers=payload.transfers,
        route_pk=payload.route_pk,
        actor=auth.user,
    )


class ZoneRenameRequest(BaseModel):
    from_zone_id: str = Field(min_length=1, description="変更前のゾーン名")
    to_zone_id: str = Field(min_length=1, max_length=255, description="変更後のゾーン名")


class ZoneDeleteRequest(BaseModel):
    zone_id: str = Field(min_length=1)
    remove_rules: bool = Field(
        default=False,
        description="このゾーンを使う運賃規則も消す。**既定は false**（黙って消さない）",
    )


@router.put(
    "/{dataset_id}/fares/zones/rename",
    summary="ゾーンの名前を変える",
    description=(
        "**運賃規則も一緒に直す。** `stops.zone_id` だけ変えると `fare_rules` の "
        "origin/destination が古い名前を指したままになり、運賃が引けなくなる"
        "（Export には出るので気付きにくい）。"
    ),
    responses={409: {"description": "DATASET_READONLY"}},
)
def rename_zone(
    payload: ZoneRenameRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return fare_service.rename_zone(
        db,
        dataset,
        from_zone_id=payload.from_zone_id,
        to_zone_id=payload.to_zone_id,
        actor=auth.user,
    )


@router.post(
    "/{dataset_id}/fares/zones/delete",
    summary="ゾーンを削除（停留所から外す）",
    description=(
        "**規則が残っているときは断る**（409 `ZONE_IN_USE` / 要件16）。ゾーンを外した"
        "だけでは `fare_rules` にその名前が残り、どの停留所にも当たらない規則になる。"
        "消すなら `remove_rules: true` と明示する。"
    ),
    responses={
        409: {"description": "ZONE_IN_USE / DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR"},
    },
)
def delete_zone(
    payload: ZoneDeleteRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return fare_service.delete_zone(
        db, dataset, zone_id=payload.zone_id, remove_rules=payload.remove_rules, actor=auth.user
    )


@router.get(
    "/{dataset_id}/fares/zones/route-stops",
    summary="路線の停留所（停車順・ゾーン付き）",
    description=(
        "**ゾーンを付ける作業の単位は路線である。** 全停留所から探させず、"
        "路線を選んでその停留所だけを停車順に出す。並びは**その路線の全便での"
        "最小 stop_sequence**（行き帰り・経由違いで便ごとに順序が違うため、"
        "代表の 1 便だけを見ると他の便にしか現れない停留所が落ちる）。"
    ),
    responses={404: {"description": "NOT_FOUND（Route が無い）"}},
)
def get_route_zone_stops(
    dataset: RequireDatasetAccess,
    db: DbSession,
    route_pk: int = Query(description="対象の路線（内部 pk）"),
) -> dict[str, Any]:
    return fare_service.route_zone_stops(db, dataset, route_pk=route_pk)


class ZoneClearRequest(BaseModel):
    remove_rules: bool = Field(
        default=False,
        description="ゾーンを使う運賃規則も消す。**既定は false**（黙って消さない）",
    )


@router.post(
    "/{dataset_id}/fares/zones/clear",
    summary="ゾーンを全部外す（ゾーン制をやり直す）",
    description=(
        "**取り込んだデータは停留所ごとにゾーンが振られていることが多い**"
        "（対キロ制のフィードは `stops.zone_id` に停留所コードを入れる）。"
        "数件のゾーンへまとめ直すには、白紙に戻せる必要がある。 "
        "規則が残っていると 409 `ZONE_IN_USE`。消すなら `remove_rules: true`。"
    ),
    responses={409: {"description": "ZONE_IN_USE / DATASET_READONLY"}},
)
def clear_zones(
    payload: ZoneClearRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    return fare_service.clear_all_zones(
        db, dataset, remove_rules=payload.remove_rules, actor=auth.user
    )


@router.get(
    "/{dataset_id}/fares/excel/export",
    summary="路線の運賃表を Excel で出力",
    description=(
        "**停留所×停留所の表をそのまま Excel にする。** 見出しは停留所名（停車順）、"
        "マスはいまの運賃（未設定は空欄）。編集して `/fares/excel/apply` へ戻せる形。"
    ),
    responses={
        200: {"content": {EXCEL_MEDIA_TYPE: {}}},
        404: {"description": "NOT_FOUND（Route が無い）"},
        422: {"description": "VALIDATION_ERROR（停留所が多すぎる路線）"},
    },
)
def export_fare_excel(
    dataset: RequireDatasetAccess,
    db: DbSession,
    route_pk: int = Query(description="対象の路線（内部 pk）"),
) -> Response:
    content = fare_excel_service.export_workbook(db, dataset, route_pk=route_pk)
    return Response(
        content=content,
        media_type=EXCEL_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="fares_route_{route_pk}.xlsx"'},
    )


@router.post(
    "/{dataset_id}/fares/excel/preview",
    summary="Excel の運賃表を読んで突き合わせ結果を返す（書き込まない）",
    description=(
        "**見出しは停留所そのもの。** `/fares/excel/export` が出す形（1 行目・"
        "1 列目に停留所名、マスに金額）をそのまま読む。**読めなかったものは黙って"
        "捨てない** — 当たらなかった見出し・読めないマス・表に出てこない停留所を"
        "名指しで返す（空欄として通すと運賃が消える）。"
    ),
    responses={422: {"description": "VALIDATION_ERROR（表として読めない / 見出しが当たらない）"}},
)
async def preview_fare_excel(
    dataset: RequireDatasetEditGtfs,
    db: DbSession,
    route_pk: int = Form(description="対象の路線。見出しはこの路線の停留所と突き合わせる"),
    file: UploadFile = File(description="運賃表（.xlsx）"),
) -> dict[str, Any]:
    content = await file.read()
    return fare_excel_service.preview(db, dataset, route_pk=route_pk, content=content)


@router.post(
    "/{dataset_id}/fares/excel/apply",
    summary="Excel の運賃表を当てる（ゾーンの割り当て + ゾーン運賃表）",
    description=(
        "**1 つの操作にする。** 停留所ごとにゾーンを付けてから運賃表を入れる、を"
        "順番にやらせると、途中で止まったときに「ゾーンはあるが運賃が無い」状態に"
        "なる。ゾーンは停留所ごとの内部の値（停留所コード）にする（人はゾーンを"
        "管理しない）。"
    ),
    responses={
        409: {"description": "DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR"},
    },
)
async def apply_fare_excel(
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
    route_pk: int = Form(description="対象の路線"),
    currency_type: str = Form(default=fare_service.DEFAULT_CURRENCY, min_length=3, max_length=3),
    payment_method: int = Form(default=fare_service.PAYMENT_ON_BOARD, ge=0, le=1),
    transfers: int | None = Form(default=None, ge=0, le=2),
    file: UploadFile = File(description="運賃表（.xlsx）"),
) -> dict[str, Any]:
    content = await file.read()
    return fare_excel_service.apply_workbook(
        db,
        dataset,
        route_pk=route_pk,
        content=content,
        currency=currency_type,
        payment_method=payment_method,
        transfers=transfers,
        actor=auth.user,
    )


class DistanceBandEntry(BaseModel):
    max_km: float = Field(gt=0, description="この区分の上限距離（km）。区分は昇順で指定する")
    price: str | float | int = Field(description="金額")


class DistanceBandRequest(BaseModel):
    """対キロ制（距離帯）の運賃表。

    **区分は距離の昇順で指定する。** 最後の区分を超える距離は最後の区分の金額を
    使うので、区分は路線の最長区間まで必ず覆う必要はない。
    """

    route_pk: int = Field(description="対象の路線。距離はこの路線の停留所間で求める")
    bands: list[DistanceBandEntry] = Field(min_length=1, description="距離帯（昇順）")
    currency_type: str = Field(default=fare_service.DEFAULT_CURRENCY, min_length=3, max_length=3)
    payment_method: int = Field(default=fare_service.PAYMENT_ON_BOARD, ge=0, le=1)
    transfers: int | None = Field(default=None, ge=0, le=2)


@router.post(
    "/{dataset_id}/fares/distance/preview",
    summary="距離帯（対キロ制）から運賃表を作る（書き込まない）",
    description=(
        "**距離は Shape 上の位置を優先し、無ければ停留所間の直線距離で近似する**"
        "（`any_approximate` で分かる）。区分は昇順の `max_km` で指定し、最後の"
        "区分を超えた距離は最後の区分の金額を使う。"
    ),
    responses={422: {"description": "VALIDATION_ERROR（距離帯が空・昇順でない・金額が不正）"}},
)
def preview_fare_distance(
    payload: DistanceBandRequest,
    dataset: RequireDatasetEditGtfs,
    db: DbSession,
) -> dict[str, Any]:
    bands = [item.model_dump() for item in payload.bands]
    return fare_distance_service.preview_distance_bands(
        db, dataset, route_pk=payload.route_pk, bands=bands
    )


@router.post(
    "/{dataset_id}/fares/distance/apply",
    summary="距離帯（対キロ制）から運賃を設定（ゾーンの割り当て + ゾーン運賃表）",
    description=(
        "**停留所ごとにゾーンを作る**（貼り付け表の `per_stop` と同じ考え方 /"
        "`_apply_per_stop`）。乗れる組（停車順で先→後）だけに運賃を書く。"
    ),
    responses={
        409: {"description": "DATASET_READONLY"},
        422: {"description": "VALIDATION_ERROR"},
    },
)
def apply_fare_distance(
    payload: DistanceBandRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> dict[str, Any]:
    bands = [item.model_dump() for item in payload.bands]
    return fare_distance_service.apply_distance_bands(
        db,
        dataset,
        route_pk=payload.route_pk,
        bands=bands,
        currency=payload.currency_type,
        payment_method=payload.payment_method,
        transfers=payload.transfers,
        actor=auth.user,
    )


@router.get(
    "/{dataset_id}/fares/zones/route-fares",
    summary="路線の運賃一覧（停留所名で確認）",
    description=(
        "**確認は運賃で見せる。** ゾーン制の設定は `zone_id`（停留所ごとのゾーン方式"
        "では停留所コードそのもの）の組で保存されるが、利用者が確かめたいのは"
        "「黒部宇奈月温泉駅 → 寺坪 はいくらか」であって内部値ではない。並びは停車順。"
    ),
    responses={404: {"description": "NOT_FOUND（Route が無い）"}},
)
def get_route_fares(
    dataset: RequireDatasetAccess,
    db: DbSession,
    route_pk: int = Query(description="対象の路線（内部 pk）"),
) -> dict[str, Any]:
    return fare_service.route_fares(db, dataset, route_pk=route_pk)
