"""仕様メタデータ API のテスト（API 設計 6-10）。

**このエンドポイントが汎用テーブル UI を駆動する。** フロントに列定義を
書き写させないための層なので、UI が必要とする情報が欠けていないこと、
そして**必須区分がプロファイルで変わること**を固定する。
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.gtfs.tables import TABLES
from tests.conftest import requires_db
from tests.factories import login_as, make_project

pytestmark = requires_db


def as_viewer(client: TestClient, session: Session) -> TestClient:
    login_as(client, session, username="viewer_spec", role="viewer")
    return client


def test_profiles_are_listed(db_client: TestClient, db_session: Session) -> None:
    client = as_viewer(db_client, db_session)

    response = client.get("/api/spec/profiles")

    assert response.status_code == 200
    body = response.json()
    names = {item["name"] for item in body["profiles"]}
    assert names == {"gtfs_jp_4", "gtfs_jp_3", "international"}
    assert body["default_profile"] in names
    assert all(item["file_count"] > 0 for item in body["profiles"])


def test_all_registered_tables_are_exposed(db_client: TestClient, db_session: Session) -> None:
    """**登録簿の全テーブルが spec API から見えること。**

    片方に足してもう片方を忘れると、そのテーブルだけ UI に出ないという
    分かりにくい欠落になる。
    """
    client = as_viewer(db_client, db_session)

    response = client.get("/api/spec/tables", params={"profile": "gtfs_jp_3"})

    exposed = {item["table"] for item in response.json()["tables"]}
    assert exposed == set(TABLES)


def test_stops_columns_include_ui_metadata(db_client: TestClient, db_session: Session) -> None:
    client = as_viewer(db_client, db_session)

    response = client.get("/api/spec/tables/stops", params={"profile": "gtfs_jp_4"})

    assert response.status_code == 200
    body = response.json()
    assert body["gtfs_file"] == "stops.txt"
    assert body["resource"] == "stops"
    assert body["tier"] == "A"
    assert body["editable"] is True
    assert body["primary_gtfs_id"] == "stop_id"
    assert body["has_geometry"] is True
    assert body["keyset_only"] is False
    assert set(body["keyword_search_columns"]) == {"stop_id", "stop_name", "stop_code"}

    columns = {item["name"]: item for item in body["columns"]}

    # 型・ラベル・演算子（UI のフィルタメニューを生成する）
    assert columns["stop_name"]["type"] == "text"
    assert columns["stop_name"]["label"]
    assert "contains" in columns["stop_name"]["filter_ops"]
    assert "contains" not in columns["stop_lat"]["filter_ops"]
    assert "between" in columns["stop_lat"]["filter_ops"]

    # 数値の範囲（クライアント側の事前検証に使う）
    assert columns["stop_lat"]["min_value"] == -90
    assert columns["stop_lat"]["max_value"] == 90

    # 列挙の候補（選択肢を出す）
    values = {item["value"] for item in columns["location_type"]["enum_values"]}
    assert values == {0, 1, 2, 3, 4}

    # 参照列は展開先が分かる
    assert columns["parent_station"]["references"] == "stops.txt"
    assert columns["parent_station"]["reference_table"] == "stops"

    # 読み仮名の対象（GTFS-JP / 設計書 A-5-4）
    readings = {item["field"]: item for item in body["reading_fields"]}
    assert readings["stop_name"]["reading_requirement"] == "必須"


def test_requirement_depends_on_profile(db_client: TestClient, db_session: Session) -> None:
    """**同じ列の必須区分がプロファイルで変わること**（設計書 A-5-5）。

    必須マークの真実をサーバに置く理由がこれである。フロントが独自に
    「GTFS の必須列」を持つと、GTFS-JP の区分と食い違う。
    """
    client = as_viewer(db_client, db_session)

    jp4 = client.get("/api/spec/tables/routes", params={"profile": "gtfs_jp_4"}).json()
    international = client.get(
        "/api/spec/tables/routes", params={"profile": "international"}
    ).json()

    def requirement(body: dict, column: str) -> str:
        return next(item for item in body["columns"] if item["name"] == column)["requirement"]

    # GTFS-JP は jp_parent_route_id を持ち、国際標準は「不要」扱い
    assert requirement(jp4, "route_id") == "必須"
    assert requirement(jp4, "agency_id") == "必須"
    # 国際標準では agency_id は条件付き
    assert requirement(international, "agency_id") != "必須"


def test_stop_times_is_marked_keyset_only(db_client: TestClient, db_session: Session) -> None:
    """UI に「この表はカーソルページング」と伝える（API 設計 6-4）。"""
    client = as_viewer(db_client, db_session)

    body = client.get("/api/spec/tables/stop_times").json()

    assert body["keyset_only"] is True


def test_virtual_tables_have_no_gtfs_file(db_client: TestClient, db_session: Session) -> None:
    """`services` / `shapes` は GTFS のファイルに対応しない（設計書 D-7 / D-8）。

    `gtfs_file` を埋めると UI が「このファイルを Export する」と誤解する。
    """
    client = as_viewer(db_client, db_session)

    services = client.get("/api/spec/tables/services").json()
    assert services["virtual"] is True
    assert services["gtfs_file"] is None
    assert services["primary_gtfs_id"] == "service_id"

    shapes = client.get("/api/spec/tables/shapes").json()
    assert shapes["virtual"] is True
    assert shapes["has_geometry"] is True

    # shapes.txt 自体は shape_points に対応する
    points = client.get("/api/spec/tables/shape_points").json()
    assert points["gtfs_file"] == "shapes.txt"
    assert points["virtual"] is False


def test_legacy_jp_tables_are_editable_but_flagged(
    db_client: TestClient, db_session: Session
) -> None:
    """**旧版 JP 拡張（Tier C）は編集できる。** ただし旧版であることを伝える。

    第4.0版では作成不要だが、旧版で出力する運用では手で作る必要があり、
    取り込んだ行を直せないのも不便である（設計書 D-14 / API 設計 6-9）。
    画面はこの旗を見て「第4.0版の出力には出ない」と添える。
    """
    client = as_viewer(db_client, db_session)

    body = client.get("/api/spec/tables", params={"profile": "gtfs_jp_3"}).json()
    tier_c = [item for item in body["tables"] if item["tier"] == "C"]

    assert tier_c, "Tier C のテーブルが無い"
    assert all(item["editable"] is True for item in tier_c)
    assert all(item["legacy_jp"] is True for item in tier_c)


def test_shape_points_stay_read_only(db_client: TestClient, db_session: Session) -> None:
    """**表から編集させないテーブルは registry で決める。**

    Tier ではなく `row_editable` が根拠である（`shape_points` は Shape Editor
    でしか触らせない。1 点直しても `shapes.geom` が追従しないため）。
    """
    client = as_viewer(db_client, db_session)

    assert client.get("/api/spec/tables/shape_points").json()["editable"] is False
    assert client.get("/api/spec/tables/shapes").json()["editable"] is True


def test_unknown_table_is_404(db_client: TestClient, db_session: Session) -> None:
    client = as_viewer(db_client, db_session)

    assert client.get("/api/spec/tables/nope").status_code == 404


def test_unknown_profile_is_404(db_client: TestClient, db_session: Session) -> None:
    client = as_viewer(db_client, db_session)

    response = client.get("/api/spec/tables/stops", params={"profile": "gtfs_jp_9"})

    assert response.status_code == 404
    assert "available" in response.json()["error"]["details"]


def test_spec_requires_authentication(db_client: TestClient) -> None:
    assert db_client.get("/api/spec/tables").status_code == 401


def test_timezone_column_offers_suggestions_and_default(
    db_client: TestClient, db_session: Session
) -> None:
    """タイムゾーンは候補と初期値を返す（画面が選択式にできるように）。

    **`enum_values` ではなく `suggestions` を使う。** 仕様上は IANA の全ゾーンが
    正当なので、値を制限してはいけない。日本のゾーンは 1 つだけなので初期値に置く。
    """
    client = as_viewer(db_client, db_session)
    columns = {
        column["name"]: column for column in client.get("/api/spec/tables/agency").json()["columns"]
    }

    timezone = columns["agency_timezone"]
    assert timezone["suggestions"] == ["Asia/Tokyo"]
    assert timezone["default_value"] == "Asia/Tokyo"
    # 値は制限しない
    assert timezone["enum_values"] == []


def test_stop_timezone_has_no_default(db_client: TestClient, db_session: Session) -> None:
    """`stops.stop_timezone` に初期値は置かない。

    **空欄は「事業者のゾーンに従う」という意味**であり（GTFS の定義）、
    埋めると冗長な指定が増える。候補だけ出す。
    """
    client = as_viewer(db_client, db_session)
    columns = {
        column["name"]: column for column in client.get("/api/spec/tables/stops").json()["columns"]
    }

    assert columns["stop_timezone"]["suggestions"] == ["Asia/Tokyo"]
    assert columns["stop_timezone"]["default_value"] is None


def test_agency_can_be_created_with_suggested_timezone(
    db_client: TestClient, db_session: Session
) -> None:
    """初期値のまま作成できる（候補外の値も受け付ける）。"""
    from app.models import Dataset

    project = make_project(db_session, name="タイムゾーン")
    db_session.add(project)
    db_session.flush()
    dataset = Dataset(project_id=project.id, name="tz", source_type="upload", status="created")
    db_session.add(dataset)
    db_session.commit()
    login_as(db_client, db_session, username="editor_tz", role="editor")

    created = db_client.post(
        f"/api/datasets/{dataset.id}/agency",
        json={
            "agency_id": "A1",
            "agency_name": "事業者",
            "agency_url": "https://example.jp",
            "agency_timezone": "Asia/Tokyo",
            "agency_lang": "ja",
        },
    )
    assert created.status_code == 201, created.text

    # 候補に無いゾーンも正当（国際仕様）
    other = db_client.post(
        f"/api/datasets/{dataset.id}/agency",
        json={
            "agency_id": "A2",
            "agency_name": "海外事業者",
            "agency_url": "https://example.com",
            "agency_timezone": "America/Los_Angeles",
            "agency_lang": "en",
        },
    )
    assert other.status_code == 201, other.text


def test_language_columns_default_to_japanese(db_client: TestClient, db_session: Session) -> None:
    """言語は日本語を初期値にする（GTFS-JP のフィードは実質 ja 固定）。

    値は制限しない（`suggestions` であって `enum_values` ではない）。
    """
    client = as_viewer(db_client, db_session)

    agency = {
        column["name"]: column for column in client.get("/api/spec/tables/agency").json()["columns"]
    }
    feed_info = {
        column["name"]: column
        for column in client.get("/api/spec/tables/feed_info").json()["columns"]
    }

    assert agency["agency_lang"]["default_value"] == "ja"
    assert feed_info["feed_lang"]["default_value"] == "ja"
    assert "en" in agency["agency_lang"]["suggestions"]


def test_ambiguous_language_columns_have_no_default(
    db_client: TestClient, db_session: Session
) -> None:
    """**どちらの意味にもなる列に初期値を置かない。**

    `translations.language` は「読み（ja-Hrkt）」と「英訳（en）」のどちらの行にも
    なる。片方へ寄せると取り違えを招くので候補だけ出す。`default_lang` は
    GTFS-JP 4 で「不要」の区分なので埋めない。
    """
    client = as_viewer(db_client, db_session)

    translations = {
        column["name"]: column
        for column in client.get("/api/spec/tables/translations").json()["columns"]
    }
    feed_info = {
        column["name"]: column
        for column in client.get("/api/spec/tables/feed_info").json()["columns"]
    }

    assert translations["language"]["default_value"] is None
    assert "ja-Hrkt" in translations["language"]["suggestions"]
    assert feed_info["default_lang"]["default_value"] is None


# =============================================================================
# 多言語（UI 設計 1-11 / API 設計 6-10）
# =============================================================================
def test_english_labels_fall_back_to_gtfs_names(db_client: TestClient, db_session: Session) -> None:
    """**訳が無ければ GTFS の識別子を返す。**

    GTFS の識別子はもともと英語なので、訳の無い列に日本語を出すより
    `stop_name` と出したほうが英語の利用者には読める。日本語を英語 UI に
    混ぜないことが要点である。
    """
    client = as_viewer(db_client, db_session)

    body = client.get("/api/spec/tables/stops", params={"lang": "en"}).json()

    assert body["label"] == "Stops"  # ファイルには英語名を用意した
    labels = {column["name"]: column["label"] for column in body["columns"]}
    assert labels["stop_name"] == "stop_name"  # 訳が無い列は列名
    # 列挙は意味が値から読めないので英語を用意した
    location_type = next(item for item in body["columns"] if item["name"] == "location_type")
    assert [item["label"] for item in location_type["enum_values"]][:2] == [
        "Stop / platform",
        "Station",
    ]


def test_japanese_is_unchanged(db_client: TestClient, db_session: Session) -> None:
    """既定は日本語（この製品は GTFS-JP を主対象にしている）。"""
    client = as_viewer(db_client, db_session)

    default = client.get("/api/spec/tables/stops").json()
    explicit = client.get("/api/spec/tables/stops", params={"lang": "ja"}).json()

    assert default["label"] == "停留所・駅"
    assert explicit["label"] == default["label"]


def test_unknown_language_is_rejected(db_client: TestClient, db_session: Session) -> None:
    """対応していない言語は 422（黙って日本語を返さない）。"""
    client = as_viewer(db_client, db_session)

    assert client.get("/api/spec/tables/stops", params={"lang": "fr"}).status_code == 422


def test_tables_have_a_menu_group(db_client: TestClient, db_session: Session) -> None:
    """**メニューの組はサーバが持つ**（UI 設計 1-3）。

    画面にテーブル名の一覧を持つと、テーブルが増えたときに直し忘れて
    メニューから消える。組の割り当てが全テーブルにあることを固定する。
    """
    client = as_viewer(db_client, db_session)

    tables = client.get("/api/spec/tables").json()["tables"]
    groups = {item["table"]: item["group"] for item in tables}

    known = {"agency", "stops", "routes", "schedule", "fares", "translations", "legacy_jp"}
    assert set(groups.values()) <= known, groups
    # 代表的な割り当て（役割で束ねていること）
    assert groups["stops"] == "stops"
    assert groups["stop_times"] == "schedule"
    assert groups["jp_offices"] == "legacy_jp"
    assert groups["fare_rules"] == "fares"


def test_only_shape_points_is_hidden_from_the_menu(
    db_client: TestClient, db_session: Session
) -> None:
    """**メニューに出さない表はサーバが決める**（UI 設計 1-3）。

    `shape_points` は書けない（`row_editable=False`）うえ、形状で絞らずに開くと
    全形状の点が並ぶだけである。メニューに置くと、来た人を毎回 shapes へ
    案内するだけの項目になる。**画面と API は残る** — shapes の行から 1 形状に
    絞って開く。

    「1 つだけ隠れている」ことを固定するのは、隠す条件が広がって
    （例えば巨大テーブル一般へ）`stop_times` が消えるのを防ぐためである。
    """
    client = as_viewer(db_client, db_session)

    tables = client.get("/api/spec/tables").json()["tables"]
    hidden = {item["table"] for item in tables if item["menu_hidden"]}

    assert hidden == {"shape_points"}
    # 同じ巨大テーブルでも stop_times は編集できるのでメニューに残す
    assert client.get("/api/spec/tables/stop_times").json()["menu_hidden"] is False


def test_internal_tables_explain_themselves(db_client: TestClient, db_session: Session) -> None:
    """**GTFS のファイルが無い表には説明を持たせる**（UI 設計 6-1）。

    `services`（運行日 ID）・`shapes`（経路形状）は GTFS に対応するファイルが
    無く、名前だけでは何の表なのかが分からない。画面はこの説明を出すので、
    ここが空だと利用者は仕様書を引くことになる。

    説明文は**そのまま画面に出る**。Markdown の強調（`**`）を書くと記号が
    文字として表示されるため、混ざっていないことも確かめる。
    """
    client = as_viewer(db_client, db_session)

    for table in ("services", "shapes", "shape_points"):
        body = client.get(f"/api/spec/tables/{table}").json()
        assert body["description"], table
        assert "**" not in body["description"], table

    # 運行日 ID は「日付そのものではない」ことが伝わる必要がある
    services = client.get("/api/spec/tables/services").json()
    assert "service_id" in services["description"]
    columns = {item["name"]: item for item in services["columns"]}
    assert columns["service_id"]["description"]
    # 定義元は編集させない（calendar / calendar_dates を直した結果として決まる）
    assert columns["source"]["editable"] is False
    # よく使う9区分は候補として出すが、値は制限しない（自由入力も可）
    assert "全日" in columns["service_id"]["suggestions"]
    assert "平日（月～金）" in columns["service_id"]["suggestions"]
    assert len(columns["service_id"]["suggestions"]) == 9


def test_fk_columns_declare_their_reference(db_client: TestClient, db_session: Session) -> None:
    """**FK として持つ列は、参照先を spec が言う**（API 設計 6-1）。

    一覧 API は FK 列を `{"pk": 10, "service_id": "平日"}` に展開して返す。
    spec が「参照である」と言わないと、画面は展開後の値を JSON のまま出す
    （「運行日 ID」の欄に `{"pk":10,...}` と表示されていた）。

    判定は**構造で行う**: `model_attr` が `_pk` で終わる列は必ず
    `reference_table` を持ち、その名前が実在すること。列を追加したときに
    書き忘れてもここで落ちる。
    """
    client = as_viewer(db_client, db_session)

    tables = client.get("/api/spec/tables").json()["tables"]
    known = {item["table"] for item in tables}
    missing: list[str] = []

    for table in tables:
        detail = client.get(f"/api/spec/tables/{table['table']}").json()
        for column in detail["columns"]:
            if not column["references"]:
                continue
            if column["reference_table"] not in known:
                missing.append(f"{table['table']}.{column['name']} -> {column['reference_table']}")

    assert missing == [], missing


def test_service_id_points_at_the_service_table(db_client: TestClient, db_session: Session) -> None:
    """運行日 ID の参照先は `services`（`calendar` ではない）。

    DB の FK も `services.pk` である。`calendar` を指すと、**calendar 行を持たない
    運行日**（例外日だけで定義したもの）を参照の選択肢に出せない。
    """
    client = as_viewer(db_client, db_session)

    for table in ("trips", "calendar_dates"):
        columns = {
            item["name"]: item for item in client.get(f"/api/spec/tables/{table}").json()["columns"]
        }
        assert columns["service_id"]["reference_table"] == "services", table

    # calendar 自身の service_id も親（services）を指す
    calendar = {
        item["name"]: item for item in client.get("/api/spec/tables/calendar").json()["columns"]
    }
    assert calendar["service_id"]["reference_table"] == "services"


def test_parent_key_columns_are_locked_on_update(
    db_client: TestClient, db_session: Session
) -> None:
    """**差し替えられない列に入力欄を出させない**（UI 設計 6-1）。

    `calendar` の pk は `service_pk` である（1 運行日に 1 行）。運行日 ID を
    別の値にする操作はサーバが拒む（`_reject_key_change`）ので、更新のときに
    入力欄を出すと「拒まれる操作」を誘うことになる。

    **`editable` は落とさない。** 作成時にはどの運行日の行かを指定する必要が
    あり、落とすと行を作れなくなる。
    """
    client = as_viewer(db_client, db_session)

    calendar = {
        item["name"]: item for item in client.get("/api/spec/tables/calendar").json()["columns"]
    }
    assert calendar["service_id"]["key_locked"] is True
    assert calendar["service_id"]["editable"] is True
    assert calendar["monday"]["key_locked"] is False

    # 親の FK が pk ではない表（例外日は 1 運行日に何行でもある）は塞がない
    dates = {
        item["name"]: item
        for item in client.get("/api/spec/tables/calendar_dates").json()["columns"]
    }
    assert dates["service_id"]["key_locked"] is False
