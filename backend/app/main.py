"""FastAPI アプリケーションのエントリポイント。

Router は HTTP 境界のみを担い、ビジネスロジックを持たない（要件51-7）。
この段階（M0）で用意するのは横断的関心事だけである:
  - 構造化ログと Request ID（要件39）
  - 統一エラー応答（要件38）
  - CORS
  - ヘルスチェック
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import (
    auth,
    dataset_diff,
    datasets,
    diffs,
    fares,
    geo,
    gis_layers,
    gtfs_tables,
    health,
    imports,
    jobs,
    project_members,
    projects,
    readings,
    routing,
    services,
    shapes,
    spec,
    stops,
    timetable,
    trips,
    users,
    validation,
)
from app.config import Settings, get_settings
from app.db import dispose_engine
from app.errors import AppError, error_response, register_exception_handlers
from app.logging import (
    configure_logging,
    endpoint_var,
    get_logger,
    new_request_id,
    request_id_var,
    user_id_var,
)
from app.security.csrf import verify_csrf

logger = get_logger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logger.info(
        "starting %s",
        settings.app_name,
        extra={
            "extra_fields": {
                "version": settings.app_version,
                "env": settings.app_env,
                "routing_engine": settings.routing_engine,
                "routing_configured": settings.routing_configured,
            }
        },
    )
    yield
    dispose_engine()
    logger.info("shutdown complete")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(level=settings.log_level, fmt=settings.log_format)

    app = FastAPI(
        title="GTFS WEB Editor (Beta) API",
        description=(
            "GTFS Static を管理・閲覧・編集する API。"
            "準拠仕様: 公共交通運行情報標準データ仕様（GTFS-JP）第4.0版の "
            "GTFS Static 基本17ファイル（Fares V2 / Flex は原本保持のみ、"
            "GTFS Realtime は未対応、GBFS は対象外）。"
        ),
        version=settings.app_version,
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        lifespan=lifespan,
    )

    _register_middleware(app, settings)
    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(projects.router)
    app.include_router(project_members.router)
    app.include_router(gis_layers.project_router)
    app.include_router(spec.router)

    # --- Dataset 配下 ---------------------------------------------------------
    # **登録順に意味がある。** GTFS テーブルの一覧は
    # `/api/datasets/{ds}/{resource}` という形なので、`summary` や `files`、
    # `validation/...` のような固定パスより後に登録しなければならない。
    # Starlette はパスが一致した最初のルートを採るため、逆順にすると
    # `/api/datasets/1/summary` が「resource=summary」と解釈され 422 になる。
    # `resource` を列挙型で受けているのも同じ事故を防ぐためだが、
    # 順序も併せて守る（`test_dataset_subpaths_are_not_shadowed` が検査する）。
    app.include_router(datasets.router)
    app.include_router(imports.router)
    app.include_router(validation.router)
    app.include_router(readings.router)
    app.include_router(services.router)
    app.include_router(trips.router)
    app.include_router(stops.router)
    app.include_router(shapes.router)
    app.include_router(timetable.router)
    app.include_router(dataset_diff.router)
    app.include_router(geo.router)
    app.include_router(gis_layers.dataset_router)
    # 固定パス（`next-id`）と旧版 JP 拡張（`/jp/{name}`）は汎用より先。
    # 前者は `/{resource}` と、後者は `/{resource}/{pk}` とセグメント数が同じで、
    # 後に登録すると resource="next-id" / pk="offices" と読まれてしまう。
    # 差分の適用は `/{ds}/diff-sets/...`。汎用テーブルより先に登録する
    app.include_router(diffs.apply_router)
    app.include_router(fares.router)
    app.include_router(gtfs_tables.helper_router)
    app.include_router(gtfs_tables.jp_router)
    app.include_router(gtfs_tables.router)

    app.include_router(diffs.router)
    app.include_router(routing.router)
    app.include_router(jobs.router)
    # 取り込みの上限。`/api/import/...` なので Dataset の順序制約とは無関係
    app.include_router(imports.limits_router)
    # GIS分析レイヤの取り込み(全国共通データ・管理者専用)。`/api/gis-layers/...`
    # なので Dataset の順序制約とは無関係
    app.include_router(gis_layers.admin_router)

    return app


def _register_middleware(app: FastAPI, settings: Settings) -> None:
    if settings.cors_allow_origins:
        # Cookie セッションを使うため allow_credentials=True が必要。
        # '*' との併用は config 側で禁止済み（設計書 I-5）。
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allow_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "X-CSRF-Token"],
            expose_headers=[REQUEST_ID_HEADER, "Retry-After"],
        )

    @app.middleware("http")
    async def csrf_protection(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """CSRF 検証（要件48 / 設計書 I-1）。

        依存性ではなくミドルウェアにしている。新しいエンドポイントで
        `Depends(verify_csrf)` を付け忘れると静かに無防備になるため、
        既定で全経路が守られ、除外をホワイトリストで明示する形にする。
        """
        try:
            verify_csrf(request)
        except AppError as exc:
            return error_response(exc.code, exc.message, exc.http_status, exc.details)
        return await call_next(request)

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Request ID の付与とアクセスログ。

        クライアントが送ってきた X-Request-ID は信用しない。ログを汚染したり
        別リクエストの ID を騙れるため、常にサーバ側で発行する。
        """
        request_id = new_request_id()
        request_id_token = request_id_var.set(request_id)
        endpoint_token = endpoint_var.set(f"{request.method} {request.url.path}")
        # 認証依存性が解決した時点で user_id が入る。ここでリセット用の
        # トークンを取っておき、リクエスト間で持ち越さないようにする。
        user_id_token = user_id_var.set(None)
        started = time.perf_counter()

        try:
            try:
                response = await call_next(request)
            except Exception:
                # ここで捕まえて自分で応答を作る。上位（ServerErrorMiddleware）へ
                # 投げ直すと、その時点では request_id の ContextVar が見えないため
                # 応答本文と X-Request-ID ヘッダから追跡情報が落ちる。
                # 500 こそ request_id が必要な場面なので、ここで確定させる。
                logger.exception("unhandled exception")
                response = error_response(
                    "INTERNAL_ERROR",
                    "サーバ内部でエラーが発生しました。管理者にリクエスト ID を伝えてください。",
                    status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

            elapsed_ms = (time.perf_counter() - started) * 1000
            response.headers[REQUEST_ID_HEADER] = request_id

            # ヘルスチェックは 10 秒ごとに来るため、正常時はログを出さない
            is_healthcheck = request.url.path.startswith("/api/health")
            if not is_healthcheck or response.status_code >= 400:
                logger.info(
                    "%s %s -> %d",
                    request.method,
                    request.url.path,
                    response.status_code,
                    extra={
                        "extra_fields": {
                            "status": response.status_code,
                            "duration_ms": round(elapsed_ms, 1),
                        }
                    },
                )

            return response
        finally:
            user_id_var.reset(user_id_token)
            endpoint_var.reset(endpoint_token)
            request_id_var.reset(request_id_token)


app = create_app()
