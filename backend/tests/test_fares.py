"""運賃の設定（方式ごとの入力 / UI 設計 13章）。

**この機能の値打ちは「方式に合った形で 1 回入れれば済む」ことにある。**
均一運賃なら、金額を 1 つ決めるだけで `fare_attributes` 1 行になり、古い規則が
残らない。テストもその筋で書く。

**消えるものを先に返すこと**（`dry_run`）も確かめる。運賃の切り替えは既存の
規則を捨てる操作であり、件数を見ずに押させてはいけない（要件16）。
"""

from __future__ import annotations

import csv
import io
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.gtfs.writer import export_to_zip
from app.integrations.archive import SafeZipArchive
from app.models import Dataset, Project
from app.models.gtfs.optional import FareAttribute, FareRule
from app.services import fare_service, import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="運賃")
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def dataset(db_session: Session, project: Project, tmp_path: Path) -> Dataset:
    item = Dataset(project_id=project.id, name="運賃設定", source_type="upload", status="ready")
    db_session.add(item)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=item.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, item, result)
    db_session.commit()
    return item


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_fare", role="editor")
    return db_client


def fares_of(db_session: Session, dataset: Dataset) -> list[FareAttribute]:
    return list(
        db_session.scalars(
            select(FareAttribute).where(FareAttribute.dataset_id == dataset.id)
        ).all()
    )


def rules_of(db_session: Session, dataset: Dataset) -> list[FareRule]:
    return list(db_session.scalars(select(FareRule).where(FareRule.dataset_id == dataset.id)).all())


# =============================================================================
# fare_id の作り方
# =============================================================================
def test_fare_id_is_derived_from_the_price() -> None:
    """**同じ金額に 1 つの `fare_id`。**

    区間ごとに別の ID を振ると、対キロ制で区間の数だけ `fare_attributes` が
    増える（実フィードでは数千行になる）。金額が同じなら 1 行で足りる。
    """
    assert fare_service.fare_id_for(Decimal("200")) == "JPY200"
    # 小数点の表現に引きずられない（`200.0000` で別 ID を作らない）
    assert fare_service.fare_id_for(Decimal("200.0000")) == "JPY200"
    assert fare_service.fare_id_for(Decimal("180.5")) == "JPY180.5"


# =============================================================================
# 要約（方式は形から読む）
# =============================================================================
def test_summary_reads_the_method_from_the_shape(client: TestClient, dataset: Dataset) -> None:
    """GTFS に「均一運賃」と書く欄は無いので、`fare_rules` の形から読む。"""
    body = client.get(f"/api/datasets/{dataset.id}/fares/summary").json()

    assert body["method"] in {"flat", "zone", "mixed", "none"}
    assert body["fare_count"] >= 1
    assert isinstance(body["zones"], list)


# =============================================================================
# 均一運賃
# =============================================================================
def test_dry_run_shows_what_disappears(client: TestClient, dataset: Dataset) -> None:
    """**消えるものを先に見せる**（要件16）。適用はしない。"""
    before_fares = client.get(
        f"/api/datasets/{dataset.id}/fare-attributes", params={"page_size": 50}
    ).json()["total"]

    plan = client.put(
        f"/api/datasets/{dataset.id}/fares/flat",
        json={"price": 250, "dry_run": True},
    )

    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["fare_id"] == "JPY250"
    assert body["applies_to_all"] is True
    assert "removed_rules" in body

    # **まだ何も変わっていない**
    after = client.get(
        f"/api/datasets/{dataset.id}/fare-attributes", params={"page_size": 50}
    ).json()["total"]
    assert after == before_fares


def test_flat_fare_leaves_one_fare_and_no_rules(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**均一運賃は 1 行 + 規則なし。** 規則が無い運賃は全便に適用される。"""
    applied = client.put(
        f"/api/datasets/{dataset.id}/fares/flat",
        json={"price": 200, "payment_method": 0, "transfers": 0},
    )
    assert applied.status_code == 200, applied.text

    db_session.expire_all()
    fares = fares_of(db_session, dataset)
    assert len(fares) == 1
    assert fares[0].fare_id == "JPY200"
    assert Decimal(fares[0].price) == Decimal("200")
    assert fares[0].transfers == 0
    # **古いゾーン規則を残さない**（残ると「ゾーンの組だけ別料金」になる）
    assert rules_of(db_session, dataset) == []


def test_flat_fare_can_be_limited_to_routes(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """路線を選べば、その路線ぶんの規則を作る（複数事業者・一部路線のため）。"""
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 10}).json()[
        "items"
    ]
    route_pks = [int(routes[0]["pk"])]

    applied = client.put(
        f"/api/datasets/{dataset.id}/fares/flat",
        json={"price": 300, "route_pks": route_pks},
    ).json()

    assert applied["created_rules"] == 1
    db_session.expire_all()
    rules = rules_of(db_session, dataset)
    assert len(rules) == 1
    assert rules[0].route_pk == route_pks[0]
    assert rules[0].origin_id is None


def test_applying_twice_does_not_pile_up(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**押し直せる操作にする。** 同じ設定を 2 回でも 1 行のまま。"""
    payload = {"price": 200}
    client.put(f"/api/datasets/{dataset.id}/fares/flat", json=payload)
    client.put(f"/api/datasets/{dataset.id}/fares/flat", json=payload)

    db_session.expire_all()
    assert len(fares_of(db_session, dataset)) == 1
    assert rules_of(db_session, dataset) == []


def test_changing_the_price_keeps_one_row(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """金額を変えたら 1 行のまま置き換わる（古い金額の行を残さない）。"""
    client.put(f"/api/datasets/{dataset.id}/fares/flat", json={"price": 200})
    client.put(f"/api/datasets/{dataset.id}/fares/flat", json={"price": 250})

    db_session.expire_all()
    fares = fares_of(db_session, dataset)
    assert [item.fare_id for item in fares] == ["JPY250"]


def test_summary_reports_flat_after_applying(client: TestClient, dataset: Dataset) -> None:
    """設定したら要約が `flat` になり、画面の初期値に使える値を返す。"""
    client.put(f"/api/datasets/{dataset.id}/fares/flat", json={"price": 210, "transfers": None})

    body = client.get(f"/api/datasets/{dataset.id}/fares/summary").json()

    assert body["method"] == "flat"
    assert body["flat"]["price"] == "210"
    assert body["flat"]["transfers"] is None


def test_invalid_input_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """金額・支払い方法・路線の指定が不正なら 422（黙って直さない）。"""
    assert (
        client.put(f"/api/datasets/{dataset.id}/fares/flat", json={"price": -1}).status_code == 422
    )
    assert (
        client.put(
            f"/api/datasets/{dataset.id}/fares/flat", json={"price": 200, "payment_method": 5}
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/datasets/{dataset.id}/fares/flat", json={"price": 200, "route_pks": [999_999]}
        ).status_code
        == 422
    )


@pytest.mark.parametrize("price", ["NaN", "Infinity", "-Infinity", "100000000"])
def test_invalid_numeric_price_is_rejected(
    client: TestClient, dataset: Dataset, price: str
) -> None:
    response = client.put(f"/api/datasets/{dataset.id}/fares/flat", json={"price": price})

    assert response.status_code == 422, response.text


def test_readonly_dataset_is_rejected(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """読み取り専用の Dataset には設定しない（要件16 の系）。"""
    dataset.is_readonly = True
    db_session.commit()

    response = client.put(f"/api/datasets/{dataset.id}/fares/flat", json={"price": 200})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATASET_READONLY"


def test_flat_fare_is_audited(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """まとめて置き換える操作なので、何を消したかを監査ログに残す（要件44）。"""
    client.put(f"/api/datasets/{dataset.id}/fares/flat", json={"price": 200})

    summary = (
        db_session.execute(
            text(
                "SELECT summary FROM audit_logs WHERE dataset_id = :ds "
                "AND entity_type = 'fare_attributes' ORDER BY id DESC LIMIT 1"
            ),
            {"ds": dataset.id},
        )
        .scalars()
        .first()
    )

    assert summary is not None
    assert "均一運賃" in summary


def test_viewer_cannot_set_fares(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """閲覧者は要約までは見られる（設定は editor 以上）。"""
    login_as(db_client, db_session, username="viewer_fare", role="viewer")

    assert db_client.get(f"/api/datasets/{dataset.id}/fares/summary").status_code == 200
    assert (
        db_client.put(f"/api/datasets/{dataset.id}/fares/flat", json={"price": 200}).status_code
        == 403
    )


# =============================================================================
# ゾーン制
# =============================================================================
def zone_stops(client: TestClient, dataset: Dataset) -> list[dict[str, object]]:
    return client.get(f"/api/datasets/{dataset.id}/stops", params={"page_size": 20}).json()["items"]


def test_zone_assignment_covers_many_stops_at_once(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**1 停留所ずつ設定させない。** まとめてゾーンを付ける。"""
    stops = zone_stops(client, dataset)
    pks = [int(stops[0]["pk"]), int(stops[1]["pk"])]

    assigned = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": pks},
    )
    assert assigned.status_code == 200, assigned.text
    body = assigned.json()
    assert body["zone_id"] == "A"
    assert body["updated"] == 2
    # **別のゾーンを塗り替えたら名指しで返す**（黙って上書きしない / 要件16）。
    # このフィクスチャは取り込み時に Z1 が付いている
    assert {item["zone_id"] for item in body["replaced"]} == {"Z1"}

    setup = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()
    zone_a = next(item for item in setup["zones"] if item["zone_id"] == "A")
    assert zone_a["stop_count"] == 2
    # 停留所コードではないゾーン名は、そのまま表示名になる
    assert zone_a["label"] == "A"

    # **ゾーンが付いていないのりばの数を返す**（運賃が決まらない停留所に気付ける）
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "", "stop_pks": [int(stops[2]["pk"])]},
    )
    after = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()
    assert after["stops_without_zone"] >= 1


def test_zone_assign_dry_run_previews_replacement_without_writing(
    client: TestClient, dataset: Dataset
) -> None:
    """**上書き前に見せる（要件16）。** `dry_run` は書き込まず、変更前後を返す。

    複数路線が同じ停留所を共有していると、片方の画面でのゾーン変更が
    もう片方の運賃設定を気付かず壊しうる（GTFS はゾーンを停留所に 1 つしか
    持てない）。適用前に「今 A、これから B になる」まで見せられることを確認する。
    """
    stops = zone_stops(client, dataset)
    pks = [int(stops[0]["pk"]), int(stops[1]["pk"])]
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": pks},
    )

    preview = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "B", "stop_pks": pks, "dry_run": True},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["zone_id"] == "B"
    assert body["updated"] == 2
    assert len(body["replaced"]) == 2
    assert {item["zone_id"] for item in body["replaced"]} == {"A"}
    assert {item["new_zone_id"] for item in body["replaced"]} == {"B"}

    # **試算は書き込まない。** ゾーンは A のまま
    setup = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()
    zone_ids = {item["zone_id"] for item in setup["zones"]}
    assert "A" in zone_ids
    assert "B" not in zone_ids


def test_zone_can_be_cleared(client: TestClient, dataset: Dataset) -> None:
    """空で送るとゾーンを外す（付け間違いを戻せる）。"""
    stops = zone_stops(client, dataset)
    pk = int(stops[0]["pk"])

    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign", json={"zone_id": "A", "stop_pks": [pk]}
    )
    cleared = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign", json={"zone_id": "", "stop_pks": [pk]}
    ).json()

    assert cleared["zone_id"] is None
    assert cleared["updated"] == 1


def test_zone_matrix_reuses_one_fare_per_price(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**金額ごとに 1 つの運賃。** 3 組で 2 種類の金額なら運賃は 2 行。"""
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "B", "stop_pks": [int(stops[1]["pk"])]},
    )

    applied = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [
                {"origin_id": "A", "destination_id": "A", "price": 200},
                {"origin_id": "A", "destination_id": "B", "price": 300},
                {"origin_id": "B", "destination_id": "A", "price": 300},
            ]
        },
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()

    assert body["pairs"] == 3
    assert {item["fare_id"] for item in body["fares"]} == {"JPY200", "JPY300"}

    db_session.expire_all()
    assert len(fares_of(db_session, dataset)) == 2
    rules = rules_of(db_session, dataset)
    assert len(rules) == 3
    assert all(rule.origin_id for rule in rules)


def test_zone_matrix_replaces_old_pairs(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**古い組を残さない。** 消したはずの区間に運賃が残らないこと。"""
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "B", "stop_pks": [int(stops[1]["pk"])]},
    )

    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [
                {"origin_id": "A", "destination_id": "B", "price": 300},
                {"origin_id": "B", "destination_id": "A", "price": 300},
            ]
        },
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={"entries": [{"origin_id": "A", "destination_id": "B", "price": 350}]},
    )

    db_session.expire_all()
    rules = rules_of(db_session, dataset)
    assert len(rules) == 1
    assert (rules[0].origin_id, rules[0].destination_id) == ("A", "B")
    assert [item.fare_id for item in fares_of(db_session, dataset)] == ["JPY350"]


def test_zone_matrix_dry_run_changes_nothing(client: TestClient, dataset: Dataset) -> None:
    """`dry_run` は何が消えるかだけ返す（要件16）。"""
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )

    before = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()
    plan = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [{"origin_id": "A", "destination_id": "A", "price": 200}],
            "dry_run": True,
        },
    ).json()

    assert plan["pairs"] == 1
    assert plan["fares"] == [{"fare_id": "JPY200", "price": "200"}]
    after = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()
    assert after["entries"] == before["entries"]


def test_unknown_zone_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """**綴り違いを通さない。** どの停留所にも当たらない規則を静かに増やさない。"""
    response = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={"entries": [{"origin_id": "ZZZ", "destination_id": "ZZZ", "price": 200}]},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"]["zone_id"] == "ZZZ"


def test_zone_matrix_is_audited(client: TestClient, db_session: Session, dataset: Dataset) -> None:
    """まとめて置き換える操作なので、何を消したかを残す（要件44）。"""
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={"entries": [{"origin_id": "A", "destination_id": "A", "price": 200}]},
    )

    summary = (
        db_session.execute(
            text(
                "SELECT summary FROM audit_logs WHERE dataset_id = :ds "
                "AND entity_type = 'fare_rules' ORDER BY id DESC LIMIT 1"
            ),
            {"ds": dataset.id},
        )
        .scalars()
        .first()
    )

    assert summary is not None
    assert "ゾーン運賃表" in summary


def test_viewer_cannot_touch_zones(
    db_client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """閲覧者はゾーンの一覧までは見られる（設定は editor 以上）。"""
    login_as(db_client, db_session, username="viewer_zone", role="viewer")

    assert db_client.get(f"/api/datasets/{dataset.id}/fares/zones").status_code == 200
    assert (
        db_client.put(
            f"/api/datasets/{dataset.id}/fares/zones/assign",
            json={"zone_id": "A", "stop_pks": [1]},
        ).status_code
        == 403
    )


def test_zone_rename_fixes_rules_too(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**改名は規則も直す。** 停留所だけ変えると運賃が引けなくなる。"""
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={"entries": [{"origin_id": "A", "destination_id": "A", "price": 200}]},
    )

    renamed = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/rename",
        json={"from_zone_id": "A", "to_zone_id": "中心部"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == {
        "from_zone_id": "A",
        "to_zone_id": "中心部",
        "stops": 1,
        "rules": 1,
    }

    setup = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()
    # フィクスチャは元から Z1 / Z2 を持つ。**A が消えて中心部になったこと**を見る
    names = [zone["zone_id"] for zone in setup["zones"]]
    assert "中心部" in names and "A" not in names
    assert setup["entries"][0]["origin_id"] == "中心部"


def test_zone_delete_refuses_while_rules_use_it(client: TestClient, dataset: Dataset) -> None:
    """**使われているゾーンを黙って消さない**（要件16）。"""
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={"entries": [{"origin_id": "A", "destination_id": "A", "price": 200}]},
    )

    refused = client.post(f"/api/datasets/{dataset.id}/fares/zones/delete", json={"zone_id": "A"})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "ZONE_IN_USE"
    assert refused.json()["error"]["details"]["rules"] == 1

    removed = client.post(
        f"/api/datasets/{dataset.id}/fares/zones/delete",
        json={"zone_id": "A", "remove_rules": True},
    ).json()
    assert removed == {"zone_id": "A", "stops": 1, "removed_rules": 1}


def test_map_data_includes_zone(client: TestClient, dataset: Dataset) -> None:
    """**地図でゾーンを塗り分けるため、停留所の GeoJSON にゾーンを入れる。**

    別の口を作ると、地図と一覧でゾーンの見え方がずれる。
    """
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )

    body = client.get(f"/api/datasets/{dataset.id}/geo/stops").json()
    properties = [feature["properties"] for feature in body["features"]]

    assert all("zone_id" in item for item in properties)
    assert any(item["zone_id"] == "A" for item in properties)


def test_zone_setup_does_not_return_a_huge_matrix(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**対キロ制のデータで表を返さない**（画面が固まるのを防ぐ）。

    停留所ごとにゾーンを振る形（実フィードで 1,034 ゾーン / 54,786 規則）では、
    ゾーン × ゾーンの表は 100 万個の入力欄になる。規模を見て中身を返さず、
    件数と「表では扱えない」ことを伝える。

    上限は**小さくして試す**（テスト用のフィードに 41 停留所は無い）。
    """
    monkeypatch.setattr(fare_service, "MATRIX_ZONE_LIMIT", 1)

    stops = client.get(f"/api/datasets/{dataset.id}/stops", params={"page_size": 5}).json()["items"]
    for index, stop in enumerate(stops[:2]):
        client.put(
            f"/api/datasets/{dataset.id}/fares/zones/assign",
            json={"zone_id": f"Z{index}", "stop_pks": [int(stop["pk"])]},
        )

    body = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()

    assert body["zone_count"] > 1
    assert body["matrix_editable"] is False
    # **中身は返さない**（件数だけ伝える）
    assert body["entries"] == []
    assert body["matrix_zone_limit"] == 1


def test_zone_setup_returns_the_matrix_when_small(client: TestClient, dataset: Dataset) -> None:
    """扱える規模なら中身を返す（打ち直させないため初期値に使う）。"""
    stops = client.get(f"/api/datasets/{dataset.id}/stops", params={"page_size": 5}).json()["items"]
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={"entries": [{"origin_id": "A", "destination_id": "A", "price": 200}]},
    )

    body = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()

    assert body["matrix_editable"] is True
    entry = body["entries"][0]
    assert (entry["origin_id"], entry["destination_id"]) == ("A", "A")
    assert entry["price"] == "200"
    assert entry["fare_id"] == "JPY200"
    # 停留所コードではないゾーンは、表示名もゾーン名のまま
    assert entry["origin_label"] == "A"


def test_route_stops_are_in_stop_order(client: TestClient, dataset: Dataset) -> None:
    """**停車順で返す。** ゾーンは路線に沿って連続するので、順番が作業の軸になる。

    pk 順・名前順で並べると「ここから〜ここまで」で挟んだ範囲が路線の途中で飛ぶ。
    """
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    route_pk = int(routes[0]["pk"])

    body = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": route_pk}
    ).json()

    assert body["route"]["pk"] == route_pk
    assert body["stops"], "路線に停留所が無い"
    sequences = [stop["sequence"] for stop in body["stops"]]
    assert sequences == sorted(sequences)
    # 画面が必要とするもの（名称・ゾーン・座標）が揃っている
    first = body["stops"][0]
    assert set(first) >= {"pk", "stop_id", "stop_name", "zone_id", "stop_lat", "stop_lon"}


def test_route_stops_reject_unknown_route(client: TestClient, dataset: Dataset) -> None:
    """知らない路線は 404（空の一覧を返して「停留所が無い」と誤解させない）。"""
    response = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": 999_999}
    )

    assert response.status_code == 404


# =============================================================================
# 確認は運賃で見せる（route-fares）
# =============================================================================
def route_and_stops(
    client: TestClient, dataset: Dataset, *, index: int = 0
) -> tuple[int, list[dict[str, object]]]:
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    route_pk = int(routes[index]["pk"])
    stops = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": route_pk}
    ).json()["stops"]
    return route_pk, stops


def assign_per_stop_zones(
    client: TestClient, dataset: Dataset, stops: list[dict[str, object]]
) -> None:
    """停留所ごとに自分のコードをゾーンにする（`_apply_per_stop` と同じ考え方）。

    route-fares の確認は「停留所の組ごとの運賃」を前提にするので、ゾーン制の
    テストのようにゾーンを 1 つにまとめず、停留所ごとに別ゾーンにしておく。
    """
    for stop in stops:
        response = client.put(
            f"/api/datasets/{dataset.id}/fares/zones/assign",
            json={"zone_id": str(stop["stop_id"]), "stop_pks": [int(stop["pk"])]},
        )
        assert response.status_code == 200, response.text


def apply_route_fare_entries(
    client: TestClient, dataset: Dataset, *, route_pk: int, entries: list[dict[str, object]]
) -> dict[str, Any]:
    response = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={"entries": entries, "route_pk": route_pk},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_route_fares_show_stop_names_in_stop_order(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**確認は運賃で見せる。**「黒部宇奈月温泉駅 → 寺坪 200円」の形で読める。

    保存は `zone_id`（停留所ごとのゾーン方式では停留所コード）だが、利用者が
    確かめたいのは内部値ではなく停留所名と金額である。並びは停車順。
    """
    route_pk, stops = route_and_stops(client, dataset)
    assign_per_stop_zones(client, dataset, stops)
    origin, destination = stops[0], stops[1]
    apply_route_fare_entries(
        client,
        dataset,
        route_pk=route_pk,
        entries=[
            {
                "origin_id": origin["stop_id"],
                "destination_id": destination["stop_id"],
                "price": 210,
            }
        ],
    )

    body = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-fares", params={"route_pk": route_pk}
    ).json()

    assert body["route"]["pk"] == route_pk
    assert body["total"] > 0
    assert body["truncated"] is False

    labels = {(item["origin_label"], item["destination_label"]) for item in body["entries"]}
    assert (origin["stop_name"], destination["stop_name"]) in labels
    # **表示は停留所名。** 内部値（停留所コード）が生のまま出ていないこと
    ids = {item["origin_id"] for item in body["entries"]}
    assert not (ids & {origin["stop_name"], destination["stop_name"]})

    # 停車順（順1 → 順2）で先頭に出る
    first = body["entries"][0]
    assert first["origin_label"] == origin["stop_name"]


def test_route_fares_only_include_this_route(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**他路線の運賃を混ぜない。** `route_pk` で絞る。"""
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    if len(routes) < 2:
        pytest.skip("複数路線が無いフィードのため対象外")

    first_pk, first_stops = route_and_stops(client, dataset, index=0)
    _, second_stops = route_and_stops(client, dataset, index=1)
    second_pk = int(routes[1]["pk"])

    assign_per_stop_zones(client, dataset, first_stops)
    assign_per_stop_zones(client, dataset, second_stops)
    apply_route_fare_entries(
        client,
        dataset,
        route_pk=first_pk,
        entries=[
            {
                "origin_id": first_stops[0]["stop_id"],
                "destination_id": first_stops[1]["stop_id"],
                "price": 210,
            }
        ],
    )

    other = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-fares", params={"route_pk": second_pk}
    ).json()

    assert other["total"] == 0
    assert other["entries"] == []


def test_route_fares_unknown_route_is_404(client: TestClient, dataset: Dataset) -> None:
    """知らない路線は 404（空の一覧を返して「運賃が無い」と誤解させない）。"""
    response = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-fares", params={"route_pk": 999_999}
    )

    assert response.status_code == 404


def test_route_fares_counts_missing_pairs(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**運賃の抜けを件数で見せる。**

    「乗れる組」は停車順で先→後の全ペア（`_apply_per_stop` と同じ定義）。
    2 停留所だけ運賃を入れても、路線には他にも停留所があるので抜けが残る。
    """
    route_pk, stops = route_and_stops(client, dataset)
    assign_per_stop_zones(client, dataset, stops)
    apply_route_fare_entries(
        client,
        dataset,
        route_pk=route_pk,
        entries=[
            {"origin_id": stops[0]["stop_id"], "destination_id": stops[1]["stop_id"], "price": 210}
        ],
    )

    body = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-fares", params={"route_pk": route_pk}
    ).json()

    n = len(stops)
    assert body["reachable_pairs"] == n * (n - 1) // 2
    # **入れたのは 1 組（A→B）だけ。** 残りは抜けとして出る
    assert body["missing_pairs"] == body["reachable_pairs"] - 1


def test_route_fares_no_gap_once_every_pair_has_a_fare(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """全区間分の運賃を入れれば、抜けは 0 になる。"""
    route_pk, stops = route_and_stops(client, dataset)
    assign_per_stop_zones(client, dataset, stops)
    entries = [
        {
            "origin_id": stops[i]["stop_id"],
            "destination_id": stops[j]["stop_id"],
            "price": 20 + i + j,
        }
        for i in range(len(stops))
        for j in range(len(stops))
        if i < j
    ]

    applied = apply_route_fare_entries(client, dataset, route_pk=route_pk, entries=entries)
    assert applied["pairs"] == len(entries)

    body = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-fares", params={"route_pk": route_pk}
    ).json()

    assert body["missing_pairs"] == 0


def test_route_fares_excludes_backward_pairs(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**利用者向けの確認一覧には「乗れる組」（停車順で先→後）だけを出す。**

    循環路線の実データで、「終点へ戻る組」だけに運賃が入り、途中どうしの逆走には
    運賃が無い、という組み方が見つかっている。逆方向の組はここには出さないが、
    `fare_rules` からは消えない（ゾーン間の運賃表には残ったまま）。
    """
    route_pk, stops = route_and_stops(client, dataset)
    if len(stops) < 2:
        pytest.skip("停留所が少ないフィードのため対象外")
    assign_per_stop_zones(client, dataset, stops)
    apply_route_fare_entries(
        client,
        dataset,
        route_pk=route_pk,
        entries=[
            {
                "origin_id": stops[0]["stop_id"],
                "destination_id": stops[1]["stop_id"],
                "price": 180,
            },
            # 逆方向(戻り)も明示的に設定する
            {
                "origin_id": stops[1]["stop_id"],
                "destination_id": stops[0]["stop_id"],
                "price": 180,
            },
        ],
    )

    body = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-fares", params={"route_pk": route_pk}
    ).json()
    pairs = {(item["origin_id"], item["destination_id"]) for item in body["entries"]}
    assert (stops[0]["stop_id"], stops[1]["stop_id"]) in pairs
    assert (stops[1]["stop_id"], stops[0]["stop_id"]) not in pairs

    # **編集画面(ゾーン間の運賃表)には両方向とも残っている。** 消したわけではない
    zones = client.get(
        f"/api/datasets/{dataset.id}/fares/zones", params={"route_pk": route_pk}
    ).json()
    zone_pairs = {(entry["origin_id"], entry["destination_id"]) for entry in zones["entries"]}
    assert (stops[0]["stop_id"], stops[1]["stop_id"]) in zone_pairs
    assert (stops[1]["stop_id"], stops[0]["stop_id"]) in zone_pairs


def test_clear_all_zones_starts_over(client: TestClient, dataset: Dataset) -> None:
    """**白紙に戻せる。** 取り込んだデータは停留所ごとにゾーンが振られている。

    数件のゾーンへまとめ直すには、まず全部外せる必要がある。規則が残っていると
    断り（409 `ZONE_IN_USE`）、`remove_rules: true` で消す（要件16）。
    """
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={"entries": [{"origin_id": "A", "destination_id": "A", "price": 200}]},
    )

    refused = client.post(f"/api/datasets/{dataset.id}/fares/zones/clear", json={})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "ZONE_IN_USE"

    cleared = client.post(
        f"/api/datasets/{dataset.id}/fares/zones/clear", json={"remove_rules": True}
    ).json()
    assert cleared["removed_rules"] == 1
    assert cleared["stops"] >= 1

    setup = client.get(f"/api/datasets/{dataset.id}/fares/zones").json()
    assert setup["zones"] == []
    assert setup["entries"] == []


def test_zone_fares_export_as_zone_rules_not_per_stop(
    client: TestClient, db_session: Session, dataset: Dataset, tmp_path: Path
) -> None:
    """**ゾーン制で入れたら、出力もゾーンの組のまま**（停留所ごとに展開しない）。

    `fare_rules.txt` は入れた組の数だけ。`stops.txt` は（もともと全停留所を書く
    ファイルなので）全行に `zone_id` が付くが、これはゾーン名であって運賃規則では
    ない。ここを混同すると「ゾーン制にしたのに数万行出た」と誤解する。
    """
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"]), int(stops[1]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "B", "stop_pks": [int(stops[2]["pk"])]},
    )
    applied = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [
                {"origin_id": "A", "destination_id": "A", "price": 200},
                {"origin_id": "A", "destination_id": "B", "price": 300},
                {"origin_id": "B", "destination_id": "A", "price": 300},
            ]
        },
    )
    assert applied.status_code == 200, applied.text
    db_session.commit()

    exported = tmp_path / "zones.zip"
    export_to_zip(db_session, dataset, exported, target_spec="gtfs_jp_4", profile="gtfs_jp_4")

    with zipfile.ZipFile(exported) as archive:
        rules = list(
            csv.DictReader(io.StringIO(archive.read("fare_rules.txt").decode("utf-8-sig")))
        )
        fares = list(
            csv.DictReader(io.StringIO(archive.read("fare_attributes.txt").decode("utf-8-sig")))
        )
        stop_rows = list(csv.DictReader(io.StringIO(archive.read("stops.txt").decode("utf-8-sig"))))

    # **規則は入れた 3 組だけ**（停留所の数には比例しない）
    assert len(rules) == 3
    assert {(row["origin_id"], row["destination_id"]) for row in rules} == {
        ("A", "A"),
        ("A", "B"),
        ("B", "A"),
    }
    # 金額は 2 種類なので運賃も 2 行
    assert {row["fare_id"] for row in fares} == {"JPY200", "JPY300"}

    # stops.txt は全停留所（もともとそういうファイル）。ゾーンは付いた行だけ
    assert len(stop_rows) > 3
    zoned = {row["zone_id"] for row in stop_rows if row.get("zone_id")}
    assert zoned == {"A", "B"}


def test_zone_matrix_can_be_scoped_to_a_route(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**路線ごとに書ける。** 便によって経路が違い、同じゾーン組でも路線ごとに
    運賃が違う場合、GTFS は `fare_rules.route_id` でそれを表す。

    **2 本目の取り込みが 1 本目を消さないこと**がこのテストの要点である。
    """
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "B", "stop_pks": [int(stops[1]["pk"])]},
    )

    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    first = int(routes[0]["pk"])
    second = int(routes[1]["pk"]) if len(routes) > 1 else None

    applied = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [{"origin_id": "A", "destination_id": "B", "price": 300}],
            "route_pk": first,
        },
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["route_pk"] == first

    db_session.expire_all()
    rules = rules_of(db_session, dataset)
    assert [rule.route_pk for rule in rules] == [first]

    if second is None:
        return

    # 2 本目を入れても 1 本目は残る
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [{"origin_id": "A", "destination_id": "B", "price": 400}],
            "route_pk": second,
        },
    )
    db_session.expire_all()
    rules = rules_of(db_session, dataset)
    assert sorted(rule.route_pk for rule in rules if rule.route_pk) == sorted([first, second])
    # **使われている運賃は消さない**（1 本目の 300 円が残る）
    assert {item.fare_id for item in fares_of(db_session, dataset)} >= {"JPY300", "JPY400"}


def test_summary_zones_include_display_labels(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**`summary` の zones にも表示名を返す。** FaresPage の一文がこれを使う。"""
    stops = zone_stops(client, dataset)
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": str(stops[0]["stop_id"]), "stop_pks": [int(stops[0]["pk"])]},
    )

    body = client.get(f"/api/datasets/{dataset.id}/fares/summary").json()
    zone = next(item for item in body["zones"] if item["zone_id"] == str(stops[0]["stop_id"]))

    assert zone["label"] == stops[0]["stop_name"]


def test_route_stops_resolve_zone_labels(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**route-stops の一覧も表示名を返す。**

    停留所ごとのゾーン方式では `zone_id` = 別の停留所コードになり得るので、
    一覧の「ゾーン」列に生のコードを出すと停留所の一覧に見えてしまう
    （実際に「Dataset全体で 1,025 件」の混乱を招いた形）。
    """
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    route_pk = int(routes[0]["pk"])
    stops = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": route_pk}
    ).json()["stops"]
    target, other = stops[0], stops[1]

    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": str(other["stop_id"]), "stop_pks": [int(target["pk"])]},
    )

    body = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": route_pk}
    ).json()
    row = next(item for item in body["stops"] if item["pk"] == target["pk"])

    assert row["zone_id"] == str(other["stop_id"])
    assert row["zone_label"] == other["stop_name"]


# =============================================================================
# ゾーン運賃表を路線で絞る（Dataset 全体の上限を回避する）
# =============================================================================
def test_zone_setup_scopes_the_matrix_limit_to_the_route(
    db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**複数路線がそれぞれ独自のゾーンを作ると、Dataset 全体では上限を超える
    ことがある**（1 路線あたりは少なくても合計で超える）。`route_pk` で絞れば、
    その路線ぶんだけで上限を判定できるので、他の路線の事情で編集が止まらない。

    テスト用フィードは路線が 1 つしか無いため、`route_zone_stops` を差し替えて
    「この路線には 1 ゾーンしか無い」状況を作る。上限も小さくして試す。
    """
    monkeypatch.setattr(fare_service, "MATRIX_ZONE_LIMIT", 1)

    whole = fare_service.zone_setup(db_session, dataset)
    # フィクスチャは元から Z1 / Z2 を持つ（2 ゾーン）。上限 1 を超えている
    assert whole["zone_count"] > 1
    assert whole["matrix_editable"] is False

    fake_stops = [{"pk": 1, "stop_id": "S1", "zone_id": "Z1", "sequence": 1}]
    monkeypatch.setattr(
        fare_service,
        "route_zone_stops",
        lambda session, ds, *, route_pk: {"route": {"pk": route_pk}, "stops": fake_stops},
    )

    scoped = fare_service.zone_setup(db_session, dataset, route_pk=999)
    assert scoped["zone_count"] == 1
    assert scoped["matrix_editable"] is True
    assert scoped["route_pk"] == 999


def test_zone_matrix_dry_run_can_be_scoped_to_a_route(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """`dry_run` も路線で絞れる。件数はその路線の規則だけを数える。"""
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    route_pk = int(routes[0]["pk"])
    route_stops = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": route_pk}
    ).json()["stops"]

    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(route_stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [{"origin_id": "A", "destination_id": "A", "price": 200}],
            "route_pk": route_pk,
        },
    )

    plan = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [{"origin_id": "A", "destination_id": "A", "price": 250}],
            "route_pk": route_pk,
            "dry_run": True,
        },
    ).json()

    assert plan["route_pk"] == route_pk
    # **この路線の 1 件だけを数える。** 他路線の規則は対象にしていない
    assert plan["replaced_zone_rules"] == 1
    assert plan["removed_route_zone_rules"] == 0


def test_zone_matrix_unknown_route_is_rejected(client: TestClient, dataset: Dataset) -> None:
    """知らない路線を指定したら 422（黙って Dataset 全体には落とさない）。"""
    response = client.put(
        f"/api/datasets/{dataset.id}/fares/zones/matrix",
        json={
            "entries": [{"origin_id": "A", "destination_id": "A", "price": 200}],
            "route_pk": 999_999,
        },
    )

    assert response.status_code == 422


def test_zone_setup_orders_route_zones_by_stop_sequence(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    """**ゾーンの並びは順路通り。** アルファベット順では紙の運賃表と対応が取れない
    （見出しの並びが乗る順と食い違うと、隣同士か遠いのかが表から読めない）。

    ゾーン名をわざと逆順（アルファベット順なら Z が先に出る）に付けて確かめる。
    """
    routes = client.get(f"/api/datasets/{dataset.id}/routes", params={"page_size": 5}).json()[
        "items"
    ]
    route_pk = int(routes[0]["pk"])
    stops = client.get(
        f"/api/datasets/{dataset.id}/fares/zones/route-stops", params={"route_pk": route_pk}
    ).json()["stops"]

    # 停車順 1 番目に「Z」、2 番目に「A」を付ける（アルファベット順なら A→Z）
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "Z", "stop_pks": [int(stops[0]["pk"])]},
    )
    client.put(
        f"/api/datasets/{dataset.id}/fares/zones/assign",
        json={"zone_id": "A", "stop_pks": [int(stops[1]["pk"])]},
    )

    body = client.get(
        f"/api/datasets/{dataset.id}/fares/zones", params={"route_pk": route_pk}
    ).json()

    ids = [zone["zone_id"] for zone in body["zones"]]
    # **停車順どおり Z が先。** アルファベット順（A が先）にはならない
    assert ids.index("Z") < ids.index("A")
