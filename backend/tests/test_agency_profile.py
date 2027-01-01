"""事業者情報（設計書 E-10 / API 設計 4-5）。

**入力の種であって、フィードの真実ではない。** ここで固定したいのは 2 点。

  1. Project に 1 度入れれば `agency` / `feed_info` / `attributions` /
     `jp_agency_info` の初期値として配られること（同じ会社名を 4 回打たない）
  2. **事業者情報を直しても既存の Dataset の行は変わらないこと。** 繋いでしまうと、
     会社概要を直した瞬間に公開済みのフィードが黙って書き換わる
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Dataset, Project
from tests.conftest import requires_db
from tests.factories import login_as, make_project

pytestmark = requires_db

PROFILE = {
    "agency_id": "7230001002032",
    "agency_name": "富山市",
    "agency_url": "https://www.city.toyama.lg.jp/",
    "agency_phone": "076-000-0000",
    "agency_email": "info@example.jp",
    "official_name": "富山市役所",
    "zip_number": "9308510",
    "address": "富山県富山市新桜町七番三十八号",
    "president_pos": "市長",
    "president_name": "山田太郎",
}


@pytest.fixture
def project(db_session: Session) -> Project:
    item = make_project(db_session, name="事業者情報")
    db_session.add(item)
    db_session.flush()
    db_session.commit()
    return item


@pytest.fixture
def dataset(db_session: Session, project: Project) -> Dataset:
    item = Dataset(project_id=project.id, name="feed", source_type="upload", status="ready")
    db_session.add(item)
    db_session.flush()
    db_session.commit()
    return item


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_profile", role="editor")
    return db_client


def defaults(client: TestClient, dataset: Dataset, table: str) -> dict[str, str]:
    response = client.get(f"/api/datasets/{dataset.id}/new-row-defaults", params={"table": table})
    assert response.status_code == 200, response.text
    return dict(response.json()["values"])


# =============================================================================
# 保存と取得
# =============================================================================
def test_unset_profile_is_not_an_error(client: TestClient, project: Project) -> None:
    """未設定でも 200。画面が「未設定です」を描けるようにする。"""
    response = client.get(f"/api/projects/{project.id}/agency-profile")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["configured"] is False
    assert body["agency_name"] is None


def test_put_creates_then_updates(client: TestClient, project: Project) -> None:
    """1:0..1 なので `PUT` 1 本（作成と更新を選ばせない / API 設計 6-9 と同じ判断）。"""
    created = client.put(f"/api/projects/{project.id}/agency-profile", json=PROFILE)

    assert created.status_code == 200, created.text
    body = created.json()
    assert body["configured"] is True
    assert body["agency_name"] == "富山市"
    version = body["version"]

    # version 無しの更新は 422（既にある場合は必須）
    assert (
        client.put(
            f"/api/projects/{project.id}/agency-profile", json={"agency_name": "後で"}
        ).status_code
        == 422
    )

    updated = client.put(
        f"/api/projects/{project.id}/agency-profile",
        json={**PROFILE, "version": version, "agency_phone": "076-111-1111"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["agency_phone"] == "076-111-1111"


def test_blank_is_stored_as_unset(client: TestClient, project: Project) -> None:
    """空白だけの入力は「未設定」にする（空白を持ち回らない）。"""
    response = client.put(
        f"/api/projects/{project.id}/agency-profile",
        json={"agency_name": "  ", "agency_url": ""},
    )

    assert response.status_code == 200, response.text
    assert response.json()["agency_name"] is None


def test_viewer_cannot_save(db_client: TestClient, db_session: Session, project: Project) -> None:
    """保存は editor 以上。"""
    login_as(db_client, db_session, username="viewer_profile", role="viewer")

    response = db_client.put(f"/api/projects/{project.id}/agency-profile", json=PROFILE)

    assert response.status_code == 403


# =============================================================================
# 新規行の初期値として配られること
# =============================================================================
def test_profile_fills_four_tables(client: TestClient, project: Project, dataset: Dataset) -> None:
    """**同じ会社名を 4 回打たせない。** 4 つの表の初期値として配る。"""
    client.put(f"/api/projects/{project.id}/agency-profile", json=PROFILE)

    agency = defaults(client, dataset, "agency")
    assert agency["agency_name"] == "富山市"
    # 法人番号は機械では採番できない値。ここで持つ意味がいちばん大きい
    assert agency["agency_id"] == "7230001002032"
    assert agency["agency_phone"] == "076-000-0000"

    feed_info = defaults(client, dataset, "feed_info")
    # 公開者を分けていなければ事業者の値を使う
    assert feed_info["feed_publisher_name"] == "富山市"
    assert feed_info["feed_publisher_url"] == PROFILE["agency_url"]

    attributions = defaults(client, dataset, "attributions")
    assert attributions["organization_name"] == "富山市"

    jp = defaults(client, dataset, "jp_agency_info")
    assert jp["agency_official_name"] == "富山市役所"
    assert jp["agency_address"] == PROFILE["address"]


def test_publisher_can_differ_from_the_operator(
    client: TestClient, project: Project, dataset: Dataset
) -> None:
    """自治体が事業者のデータを公開する場合。分けて持てる。"""
    client.put(
        f"/api/projects/{project.id}/agency-profile",
        json={**PROFILE, "publisher_name": "富山県", "publisher_url": "https://example.pref/"},
    )

    feed_info = defaults(client, dataset, "feed_info")

    assert feed_info["feed_publisher_name"] == "富山県"
    assert defaults(client, dataset, "agency")["agency_name"] == "富山市"


def test_profile_does_not_touch_existing_rows(
    client: TestClient, project: Project, dataset: Dataset
) -> None:
    """**繋がない。** 事業者情報を直しても、既にある行は変わらない。

    繋いでしまうと、会社概要を直した瞬間に公開済みのフィードが黙って
    書き換わる。値の真実は各 Dataset の行にある。
    """
    client.put(f"/api/projects/{project.id}/agency-profile", json=PROFILE)
    created = client.post(
        f"/api/datasets/{dataset.id}/agency",
        json={
            "agency_id": "7230001002032",
            "agency_name": "富山市",
            "agency_url": PROFILE["agency_url"],
            "agency_timezone": "Asia/Tokyo",
            "agency_lang": "ja",
        },
    )
    assert created.status_code == 201, created.text
    pk = created.json()["pk"]

    profile = client.get(f"/api/projects/{project.id}/agency-profile").json()
    client.put(
        f"/api/projects/{project.id}/agency-profile",
        json={**PROFILE, "version": profile["version"], "agency_name": "改名後の市"},
    )

    row = client.get(f"/api/datasets/{dataset.id}/agency/{pk}").json()
    assert row["agency_name"] == "富山市"


def test_defaults_are_empty_without_a_profile(client: TestClient, dataset: Dataset) -> None:
    """未設定の Project では何も配らない（空欄のままにする）。"""
    assert defaults(client, dataset, "agency") == {}
    assert defaults(client, dataset, "feed_info") == {}


def test_id_suggestion_still_works_for_other_tables(
    client: TestClient, project: Project, dataset: Dataset
) -> None:
    """事業者情報を入れても、ID の提案は変わらない（合流しても壊さない）。"""
    client.put(f"/api/projects/{project.id}/agency-profile", json=PROFILE)

    assert defaults(client, dataset, "stops") == {"stop_id": "1"}
    assert defaults(client, dataset, "routes") == {"route_id": "1"}
