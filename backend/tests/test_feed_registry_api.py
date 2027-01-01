"""リポジトリ取り込み API のテスト（API 設計 5-2）。

**外部サービスへ出ない。** Adapter を差し替え、API の契約だけを検証する。
取り込み本体は URL 取り込みと同じ Job なので、ここでは「Job が正しく積まれるか」
「取り込み元が記録されるか」までを見る。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.integrations.feed_registry import reset_feed_registries
from app.integrations.feed_registry.base import (
    FeedNotFoundInRegistryError,
    FeedRegistryAdapter,
    FeedRegistryUnavailableError,
    RegistryCapabilities,
    RegistryFeed,
)
from app.models import Dataset, Job
from tests.conftest import requires_db
from tests.factories import login_as, make_project

pytestmark = requires_db

TODAY = date.today()

FEEDS = (
    RegistryFeed(
        organization_id="toyamachitetsu",
        organization_name="富山地方鉄道",
        feed_id="bus",
        feed_name="路線バス",
        download_url="https://api.gtfs-data.jp/v2/organizations/toyamachitetsu/feeds/bus/files/feed.zip?uid=x",
        valid_from=TODAY - timedelta(days=30),
        valid_to=TODAY + timedelta(days=300),
        prefecture_id=16,
        prefecture="富山県",
        license_id="CC BY 4.0",
    ),
)


class FakeRegistry(FeedRegistryAdapter):
    name = "gtfs_data_jp"
    label = "GTFS データリポジトリ（テスト）"

    def __init__(self, *, available: bool = True) -> None:
        self.available = available
        self.get_feed_calls: list[tuple[str, str]] = []
        self.get_feed_rids: list[str] = []

    def capabilities(self) -> RegistryCapabilities:
        return RegistryCapabilities(
            name=self.name,
            label=self.label,
            available=self.available,
            feed_count=len(FEEDS) if self.available else None,
            reason=None if self.available else "接続できません。",
            catalog_url="https://gtfs-data.jp/",
        )

    def search(
        self,
        *,
        keyword: str | None = None,
        prefecture_id: int | None = None,
        include_expired: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RegistryFeed], int]:
        if not self.available:
            raise FeedRegistryUnavailableError()
        items = [
            feed
            for feed in FEEDS
            if (keyword is None or keyword in feed.organization_name)
            and (prefecture_id is None or feed.prefecture_id == prefecture_id)
        ]
        return items[offset : offset + limit], len(items)

    def get_feed(self, organization_id: str, feed_id: str, *, rid: str = "current") -> RegistryFeed:
        self.get_feed_calls.append((organization_id, feed_id))
        self.get_feed_rids.append(rid)
        for feed in FEEDS:
            if feed.organization_id == organization_id and feed.feed_id == feed_id:
                if rid == "current":
                    return feed
                # 実装と同じ規則: current 以外は URL だけ差し替え、
                # メタデータは持ち帰らない
                return replace(
                    feed,
                    download_url=f"{feed.download_url}&rid={rid}",
                    valid_from=None,
                    valid_to=None,
                    last_updated_at=None,
                    published_at=None,
                    file_uid=None,
                )
        raise FeedNotFoundInRegistryError()


def install(monkeypatch: pytest.MonkeyPatch, registries: tuple[FeedRegistryAdapter, ...]) -> None:
    """Adapter を差し替える。

    2 箇所を差し替えるのは、`feed_registry_service` が `get_feed_registries` を
    名前で import しており、`get_feed_registry`（選択側）はモジュール変数を
    参照するためである。片方だけ差し替えると検索と取り込みで別の Adapter を
    見ることになる。
    """
    # 差し替える前に捨てる（差し替え後は lru_cache ではなくなる）
    reset_feed_registries()
    monkeypatch.setattr("app.integrations.feed_registry.get_feed_registries", lambda: registries)
    monkeypatch.setattr(
        "app.services.feed_registry_service.get_feed_registries", lambda: registries
    )


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> FakeRegistry:
    fake = FakeRegistry()
    install(monkeypatch, (fake,))
    # **名前解決に依存させない。** SSRF 検証は実 DNS を引くため、テストの
    # 結果がネットワークの状態（DNS64 の有無など）で変わってしまう。
    # 検証そのものは test_http_fetcher.py が担当し、ここでは
    # 「Job が積まれるか」だけを見る。
    monkeypatch.setattr(
        "app.services.feed_registry_service.validate_url",
        lambda url: SimpleNamespace(
            url=url,
            hostname="api.gtfs-data.jp",
            port=443,
            addresses=("203.0.113.10",),
            scheme="https",
        ),
    )
    return fake


@pytest.fixture(autouse=True)
def no_celery(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Celery へ積む部分を差し替える（Redis に依存させない）。"""
    enqueued: list[int] = []
    from app.services import job_service

    def fake_enqueue_job(session: object, job: Job, task: object, **_: object) -> None:
        enqueued.append(job.id)

    monkeypatch.setattr(job_service, "enqueue_job", fake_enqueue_job)
    return enqueued


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    project = make_project(db_session, name="リポジトリ取り込み")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="feed", source_type="upload", status="created")
    db_session.add(ds)
    db_session.commit()
    return ds


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_registry", role="editor")
    return db_client


# =============================================================================
# カタログ
# =============================================================================
def test_list_repositories(client: TestClient, registry: FakeRegistry) -> None:
    response = client.get("/api/import/repositories")

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["name"] == "gtfs_data_jp"
    assert item["available"] is True
    assert item["feed_count"] == 1


def test_unavailable_registry_is_listed_with_reason(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**使えないことを一覧で伝える。** 画面が理由を出せるようにする。"""
    fake = FakeRegistry(available=False)
    install(monkeypatch, (fake,))

    item = client.get("/api/import/repositories").json()["items"][0]

    assert item["available"] is False
    assert item["reason"]


def test_search_feeds(client: TestClient, registry: FakeRegistry) -> None:
    response = client.get(
        "/api/import/repositories/gtfs_data_jp/feeds", params={"q": "富山", "pref_id": 16}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    feed = body["items"][0]
    assert feed["key"] == "toyamachitetsu/bus"
    assert feed["prefecture"] == "富山県"
    assert feed["expired"] is False
    # **ダウンロード URL を返さない**（任意の URL を差し込ませない）
    assert "download_url" not in feed
    # 都道府県の対応表を添える（API はコードしか返さないため）
    assert {"id": 16, "name": "富山県"} in body["prefectures"]


def test_search_rejects_out_of_range_prefecture(client: TestClient, registry: FakeRegistry) -> None:
    assert (
        client.get(
            "/api/import/repositories/gtfs_data_jp/feeds", params={"pref_id": 48}
        ).status_code
        == 422
    )


def test_search_unknown_registry_is_404(client: TestClient, registry: FakeRegistry) -> None:
    response = client.get("/api/import/repositories/mobility_database/feeds")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "FEED_NOT_FOUND_IN_REGISTRY"


def test_search_unavailable_is_502(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRegistry(available=False)
    install(monkeypatch, (fake,))

    response = client.get("/api/import/repositories/gtfs_data_jp/feeds")

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "FEED_REGISTRY_UNAVAILABLE"


def test_viewer_can_browse_but_not_import(
    db_client: TestClient, db_session: Session, dataset: Dataset, registry: FakeRegistry
) -> None:
    """カタログの閲覧は viewer でよい。取り込みは import 権限。"""
    login_as(db_client, db_session, username="viewer_registry", role="viewer")

    assert db_client.get("/api/import/repositories").status_code == 200
    assert db_client.get("/api/import/repositories/gtfs_data_jp/feeds").status_code == 200
    response = db_client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus"},
    )
    assert response.status_code == 403


# =============================================================================
# 取り込み
# =============================================================================
def test_import_from_repository_queues_job(
    client: TestClient,
    db_session: Session,
    dataset: Dataset,
    registry: FakeRegistry,
    no_celery: list[int],
) -> None:
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus", "replace": True},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["type"] == "IMPORT_REPOSITORY"
    assert body["status"] == "queued"
    # URL 取り込みと同じ Job を通す（取り込み本体を増やさない）
    assert no_celery == [body["job_id"]]

    db_session.expire_all()
    updated = db_session.get(Dataset, dataset.id)
    assert updated is not None
    assert updated.status == "importing"
    assert updated.source_type == "repository"
    # **取り込み元をたどれるようにする**
    assert updated.source_repository_id == "gtfs_data_jp:toyamachitetsu/bus"
    assert updated.source_url is not None and "feed.zip" in updated.source_url

    job = db_session.get(Job, body["job_id"])
    assert job is not None
    assert job.params["repository_id"] == "gtfs_data_jp:toyamachitetsu/bus"


def test_import_from_repository_sets_revision_role(
    client: TestClient,
    db_session: Session,
    dataset: Dataset,
    registry: FakeRegistry,
    no_celery: list[int],
) -> None:
    """改正前/改正後/現行のラベルは取り込みと独立に Dataset へ直接反映する。"""
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={
            "organization_id": "toyamachitetsu",
            "feed_id": "bus",
            "revision_role": "pre_revision",
        },
    )

    assert response.status_code == 202, response.text

    db_session.expire_all()
    updated = db_session.get(Dataset, dataset.id)
    assert updated is not None
    assert updated.revision_role == "pre_revision"


def test_import_from_repository_without_revision_role_leaves_it_unset(
    client: TestClient,
    db_session: Session,
    dataset: Dataset,
    registry: FakeRegistry,
    no_celery: list[int],
) -> None:
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus"},
    )

    assert response.status_code == 202, response.text

    db_session.expire_all()
    updated = db_session.get(Dataset, dataset.id)
    assert updated is not None
    assert updated.revision_role is None


def test_import_from_repository_defaults_to_current_rid(
    client: TestClient, dataset: Dataset, registry: FakeRegistry, no_celery: list[int]
) -> None:
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus"},
    )

    assert response.status_code == 202, response.text
    assert registry.get_feed_rids == ["current"]


def test_import_from_repository_with_prev_rid(
    client: TestClient,
    db_session: Session,
    dataset: Dataset,
    registry: FakeRegistry,
    no_celery: list[int],
) -> None:
    """**過去の版を選んだことが後から分かる。** `repository_id` に rid を添える。"""
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus", "rid": "prev_1"},
    )

    assert response.status_code == 202, response.text
    assert registry.get_feed_rids == ["prev_1"]

    db_session.expire_all()
    updated = db_session.get(Dataset, dataset.id)
    assert updated is not None
    assert updated.source_repository_id == "gtfs_data_jp:toyamachitetsu/bus@prev_1"
    # current 以外を選んだ版の URL には rid が含まれる
    assert updated.source_url is not None and "rid=prev_1" in updated.source_url


def test_import_from_repository_rejects_unknown_rid(
    client: TestClient, dataset: Dataset, registry: FakeRegistry
) -> None:
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus", "rid": "prev_9"},
    )

    assert response.status_code == 422


def test_url_is_resolved_at_import_time(
    client: TestClient, dataset: Dataset, registry: FakeRegistry
) -> None:
    """**検索結果の URL を受け取らない。** 署名付き URL の期限があるため。"""
    client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus"},
    )

    assert registry.get_feed_calls == [("toyamachitetsu", "bus")]


def test_import_rejects_url_in_payload(
    client: TestClient, dataset: Dataset, registry: FakeRegistry
) -> None:
    """URL を混ぜても無視される（余計な取り込み経路を作らない）。"""
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={
            "organization_id": "toyamachitetsu",
            "feed_id": "bus",
            "url": "http://169.254.169.254/latest/meta-data/",
        },
    )

    assert response.status_code == 202
    assert registry.get_feed_calls == [("toyamachitetsu", "bus")]


def test_import_unknown_feed_is_404(
    client: TestClient, dataset: Dataset, registry: FakeRegistry
) -> None:
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "nope", "feed_id": "nope"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "FEED_NOT_FOUND_IN_REGISTRY"


def test_import_while_importing_is_rejected(
    client: TestClient, db_session: Session, dataset: Dataset, registry: FakeRegistry
) -> None:
    dataset.status = "importing"
    db_session.commit()

    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATASET_BUSY"


def test_import_requires_ids(client: TestClient, dataset: Dataset, registry: FakeRegistry) -> None:
    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository", json={"organization_id": ""}
    )

    assert response.status_code == 422


def test_import_when_registry_disabled(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """無効化されていても**アップロード経路は使える**（設計書 H-1 と同じ考え）。"""
    install(monkeypatch, ())

    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "toyamachitetsu", "feed_id": "bus"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "FEED_REGISTRY_NOT_CONFIGURED"

    # 同じ状態で ZIP のアップロードは受け付ける（415 は認可を通過した証拠）
    upload = client.post(
        f"/api/datasets/{dataset.id}/import/upload",
        files={"file": ("x.zip", b"not a zip", "application/zip")},
    )
    assert upload.status_code == 415


def test_registry_url_is_validated(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**リポジトリが返した URL も検証する。** 相手を信用しない（設計書 I-4）。

    ここでは `validate_url` を差し替えず、DNS を引かない loopback を使う。
    """

    class Hostile(FakeRegistry):
        def get_feed(
            self, organization_id: str, feed_id: str, *, rid: str = "current"
        ) -> RegistryFeed:
            return RegistryFeed(
                organization_id=organization_id,
                organization_name="悪意のあるリポジトリ",
                feed_id=feed_id,
                feed_name="内部アドレス",
                download_url="http://127.0.0.1:8000/api/health",
            )

    install(monkeypatch, (Hostile(),))

    response = client.post(
        f"/api/datasets/{dataset.id}/import/repository",
        json={"organization_id": "x", "feed_id": "y"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "URL_NOT_ALLOWED"
