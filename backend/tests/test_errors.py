"""統一エラー応答のテスト（要件38）。"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.errors import (
    ConflictError,
    NotFoundError,
    VersionConflictError,
    register_exception_handlers,
)


class _Body(BaseModel):
    name: str
    count: int


def _build_app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)
    router = APIRouter()

    @router.get("/not-found")
    def _not_found() -> None:
        raise NotFoundError("停留所が見つかりません。")

    @router.get("/conflict")
    def _conflict() -> None:
        raise VersionConflictError(details={"expected_version": 3, "current_version": 5})

    @router.get("/custom-conflict")
    def _custom_conflict() -> None:
        raise ConflictError(
            "この停留所は 1,284 件の stop_times から参照されています。",
            code="REFERENCED",
            details={"references": [{"table": "stop_times", "count": 1284}]},
        )

    @router.get("/boom")
    def _boom() -> None:
        raise RuntimeError("internal detail that must not leak: SELECT * FROM users")

    @router.post("/validate")
    def _validate(body: _Body) -> dict[str, str]:
        return {"name": body.name}

    app.include_router(router)
    return app


def _client() -> TestClient:
    return TestClient(_build_app(), raise_server_exceptions=False)


def test_app_error_shape() -> None:
    response = _client().get("/not-found")

    assert response.status_code == 404
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["message"] == "停留所が見つかりません。"


def test_version_conflict_carries_current_state() -> None:
    """409 は現在値を details に含む（API 設計 1-7）。

    フロントが再取得なしに差分を表示できるようにするため。
    """
    response = _client().get("/conflict")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "VERSION_CONFLICT"
    assert error["details"]["current_version"] == 5


def test_code_can_be_overridden_per_raise() -> None:
    response = _client().get("/custom-conflict")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "REFERENCED"
    assert error["details"]["references"][0]["count"] == 1284


def test_unhandled_exception_does_not_leak_internals() -> None:
    """Stack Trace や SQL を応答に出さない（要件38）。"""
    response = _client().get("/boom")

    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "INTERNAL_ERROR"
    assert "SELECT" not in error["message"]
    assert "RuntimeError" not in error["message"]
    assert "Traceback" not in response.text


def test_request_validation_error_is_converted_to_field_details() -> None:
    """FastAPI 既定の形式ではなく統一形式へ変換する。"""
    response = _client().post("/validate", json={"count": "not-a-number"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    fields = {detail["field"] for detail in error["details"]}
    assert "name" in fields
    assert "count" in fields


def test_unknown_route_uses_unified_shape() -> None:
    """FastAPI 内部の 404 も同じ形にする。"""
    response = _client().get("/no-such-route")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_500_still_carries_request_id() -> None:
    """未処理例外でも request_id が本文とヘッダに残る（要件39）。

    500 は最も追跡情報が必要な場面である。ミドルウェアより上位へ例外を投げ直すと
    ContextVar が見えず request_id が落ちるため、ミドルウェア内で応答を確定させて
    いる。その振る舞いをここで固定する。
    """
    from app.main import create_app

    app = create_app()

    @app.get("/__test_boom")
    def _boom() -> None:
        raise RuntimeError("secret internal detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/__test_boom")

    assert response.status_code == 500
    header_request_id = response.headers.get("X-Request-ID")
    body_request_id = response.json()["error"].get("request_id")

    assert header_request_id is not None
    assert body_request_id == header_request_id
    assert "secret internal detail" not in response.text
