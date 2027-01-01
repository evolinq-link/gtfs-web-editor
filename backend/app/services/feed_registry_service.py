"""GTFS データリポジトリからの取り込み（API 設計 5-2）。

**取り込み経路を増やすが、取り込み本体は増やさない。** リポジトリから得るのは
ZIP の URL であり、そこから先は URL 取り込みとまったく同じ Job を通る
（ダウンロード・SSRF 再検証・展開・版判定・検証）。

ここが持つ責務は 3 つだけである。

  1. カタログの検索結果を API の形へ整える
  2. 取り込み直前に**その場で URL を解決する**（署名付き URL の期限のため）
  3. 取り込み元をたどれるように `source_repository_id` を残す（要件40 の精神）
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.integrations.feed_registry import (
    DEFAULT_FEED_RID,
    PREFECTURES,
    RegistryFeed,
    get_feed_registries,
    get_feed_registry,
)
from app.integrations.http_fetcher import validate_url
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.operations import Job
from app.models.user import User
from app.services import import_service

logger = get_logger(__name__)

# 1 回の検索で返す上限。カタログは 500 件強なので十分。
MAX_LIMIT = 200


def list_registries() -> list[dict[str, Any]]:
    """利用可能なリポジトリと、その状態（API 設計 5-2）。

    **到達できない場合も一覧には出す。** `available: false` と理由を返し、
    画面が「なぜ使えないか」を説明できるようにする。
    """
    return [registry.capabilities().to_dict() for registry in get_feed_registries()]


def search_feeds(
    name: str,
    *,
    keyword: str | None = None,
    prefecture_id: int | None = None,
    include_expired: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    registry = get_feed_registry(name)
    today = date.today()
    feeds, total = registry.search(
        keyword=keyword,
        prefecture_id=prefecture_id,
        include_expired=include_expired,
        limit=min(limit, MAX_LIMIT),
        offset=offset,
    )

    return {
        "registry": registry.name,
        "items": [feed.to_dict(today=today) for feed in feeds],
        "total": total,
        "limit": min(limit, MAX_LIMIT),
        "offset": offset,
        "has_more": offset + len(feeds) < total,
        # 画面の絞り込みに使う。**API はコードしか返さないため名前を添える**
        "prefectures": [{"id": key, "name": value} for key, value in sorted(PREFECTURES.items())],
    }


def start_import(
    session: Session,
    dataset: Dataset,
    *,
    registry_name: str,
    organization_id: str,
    feed_id: str,
    replace: bool,
    actor: User,
    revision_role: str | None = None,
    rid: str = DEFAULT_FEED_RID,
) -> tuple[Job, RegistryFeed]:
    """リポジトリのフィードを取り込む Job を積む。

    **URL は今この瞬間に解決する。** 検索結果の URL を画面から受け取らないのは、
    (a) 署名付き URL に期限があること、(b) 任意の URL を取り込み経路へ
    差し込ませないこと（SSRF の入口を増やさない）の 2 つの理由である。

    `revision_role`（現行 / 改正前 / 改正後）は表示専用のラベルで、
    取り込み本体（Job）とは独立に Dataset へ直接反映する。

    `rid` は gtfs-data.jp の版指定（`current` / `prev_1..3` / `next_1..3` /
    `next`）。**`current` 以外を選んだことが後から分かるように**
    `repository_id` へ添える（`要件40` の精神。「なぜこの版なのか」を
    見失わないため）。
    """
    registry = get_feed_registry(registry_name)
    feed = registry.get_feed(organization_id, feed_id, rid=rid)

    # リポジトリが返した URL も検証する。**相手を信用しない**（設計書 I-4）
    validated = validate_url(feed.download_url)
    logger.info(
        "feed registry import accepted",
        extra={
            "extra_fields": {
                "dataset_id": dataset.id,
                "registry": registry.name,
                "feed": feed.key,
                "rid": rid,
                "hostname": validated.hostname,
                "expired": feed.is_expired(date.today()),
            }
        },
    )

    repository_id = f"{registry.name}:{feed.key}"
    if rid != DEFAULT_FEED_RID:
        repository_id = f"{repository_id}@{rid}"

    job = import_service.prepare_import(
        session,
        dataset,
        actor=actor,
        source_type="repository",
        url=feed.download_url,
        repository_id=repository_id,
        replace=replace,
    )
    if revision_role is not None:
        dataset.revision_role = revision_role
        dataset.updated_by = actor.id
    return job, feed


__all__ = ["MAX_LIMIT", "list_registries", "search_feeds", "start_import"]
