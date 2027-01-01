"""共通スキーマ。

OpenAPI に載せる型を定義する。エラー応答の形をここで宣言しておくことで、
`openapi-typescript` が生成するフロント型でもエラーが型として扱える
（API 設計 13章）。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """フィールド単位のエラー（422 で使う）。"""

    field: str
    code: str
    message: str


class ErrorBody(BaseModel):
    code: str = Field(description="機械可読なエラーコード。フロントの分岐はこれを見る")
    message: str = Field(description="利用者向けメッセージ。内部情報は含まない")
    details: Any | None = Field(default=None, description="コードごとに形が決まる追加情報")
    request_id: str | None = Field(default=None, description="ログ突合用。X-Request-ID と同値")


class ErrorResponse(BaseModel):
    error: ErrorBody


CheckStatus = Literal["ok", "error", "not_configured", "unknown"]


class HealthResponse(BaseModel):
    """`GET /api/health`（API 設計 11章）。

    `routing_engine` が `not_configured` でも `status` は `ok` とする。
    経路探索は任意機能であり、未構成でデプロイが失敗するのは不適切である。
    """

    status: Literal["ok", "degraded"]
    version: str
    commit: str
    app_env: str
    checks: dict[str, CheckStatus]


class LivenessResponse(BaseModel):
    """`GET /api/health/live`。外部依存を見ない。コンテナの healthcheck 用。"""

    status: Literal["ok"]
