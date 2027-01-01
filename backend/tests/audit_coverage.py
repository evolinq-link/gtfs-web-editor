"""変更操作が監査ログに残ることを、API のテスト全体で確かめる仕組み（受入条件 AC-19）。

`db_client` はこのクライアントを使う。**成功した POST / PUT / PATCH / DELETE が DB の
データを書き換えたのに `audit_logs` へ何も足していなければ、その場でテストを失敗させる。**
試算（dry run）や、同じ値での更新のように何も書き換えない要求は対象にならない。
個別のテストを書き忘れても、そのエンドポイントを使うテストが 1 つでもあれば
記録漏れに気付ける。

記録しなくてよい操作は `NOT_AUDITED` へ理由とともに書く。
"""

from __future__ import annotations

import re
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from starlette.routing import Match

from app.models.operations import AuditLog

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

NOT_AUDITED: dict[str, str] = {
    "POST /api/auth/login": "ログインはセッションの発行で、データの変更ではない",
    "POST /api/auth/login/mfa": "ログインはセッションの発行で、データの変更ではない",
    "POST /api/auth/logout": "自分のセッションを終えるだけ",
    "POST /api/auth/mfa/setup": "仮の秘密鍵の発行。有効化は mfa/confirm が記録する",
    "POST /api/auth/password-reset/request": "申請だけ。変更は password-reset/confirm が記録する",
    "POST /api/auth/signup/request": "申請だけ。登録は signup/confirm が記録する",
    "POST /api/datasets/{dataset_id}/import/upload": "受付だけ。取り込みは Worker が記録する",
    "POST /api/datasets/{dataset_id}/import/url": "受付だけ。取り込みは Worker が記録する",
    "POST /api/datasets/{dataset_id}/import/repository": "受付だけ。取り込みは Worker が記録する",
    "POST /api/datasets/{dataset_id}/exports": "受付だけ。出力は Worker が記録する",
    "POST /api/datasets/{dataset_id}/validation/runs": "検査は GTFS データを変えない",
    "POST /api/jobs/{job_id}/cancel": "ジョブの状態だけが変わる（jobs に残る）",
}

# `INSERT INTO t` / `UPDATE t` / `DELETE FROM t`。先頭に WITH が付く形も拾う
_WRITE = re.compile(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+\"?([a-z_]+)", re.IGNORECASE)
# データの変更とみなさない表。セッションの最終利用時刻は要求のたびに変わる
_IGNORED_TABLES = frozenset({"audit_logs", "user_sessions", "set"})


class AuditCheckingClient(TestClient):
    def __init__(self, app: FastAPI, **kwargs: Any) -> None:
        super().__init__(app, **kwargs)
        self._endpoints = _endpoints(app)
        self._recorded = 0
        self._written: set[str] = set()

    def __enter__(self) -> AuditCheckingClient:
        event.listen(AuditLog, "after_insert", self._count)
        event.listen(Engine, "before_cursor_execute", self._watch)
        super().__enter__()
        return self

    def __exit__(self, *args: Any) -> None:
        event.remove(Engine, "before_cursor_execute", self._watch)
        event.remove(AuditLog, "after_insert", self._count)
        super().__exit__(*args)

    def _count(self, *_: Any) -> None:
        self._recorded += 1

    def _watch(self, _conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if not statement.lstrip().upper().startswith("SELECT"):
            tables = {table.lower() for table in _WRITE.findall(statement)}
            self._written |= tables - _IGNORED_TABLES

    def request(self, method: str, url: Any, **kwargs: Any) -> httpx.Response:  # type: ignore[override]
        before = self._recorded
        self._written.clear()
        response = super().request(method, url, **kwargs)
        if (
            method.upper() in MUTATING_METHODS
            and response.is_success
            and self._written
            and self._recorded == before
        ):
            key = self._endpoint_key(method.upper(), response.request.url.path)
            if key is not None and key not in NOT_AUDITED:
                raise AssertionError(
                    f"{key} は {sorted(self._written)} を書き換えたのに、監査ログへ何も"
                    "残していません。Service で audit_service.record を呼ぶか、記録しない"
                    "理由を tests/audit_coverage.py の NOT_AUDITED に書いてください。"
                )
        return response

    def _endpoint_key(self, method: str, path: str) -> str | None:
        scope = {"type": "http", "method": method, "path": path, "root_path": ""}
        for key, route in self._endpoints:
            if route.matches(scope)[0] is Match.FULL:
                return key
        return None


def _endpoints(app: FastAPI) -> list[tuple[str, Any]]:
    """登録順（= 実際に選ばれる順）の (METHOD /path, route)。"""
    from tests.test_permissions import _iter_api_routes

    return [
        (f"{method} {route.path}", route)
        for route in _iter_api_routes(app)
        for method in route.methods
        if method in MUTATING_METHODS
    ]
