"""統一エラー応答（要件38 / API 設計 1-12・2章）。

    {"error": {"code": "...", "message": "...", "details": ..., "request_id": "..."}}

方針:
  - `code` は機械可読。フロントの分岐はこれだけを見る
  - `message` は利用者向け日本語。Stack Trace・SQL・内部パスを含めない
  - 詳細は Backend ログにのみ残し、`request_id` で突合する（要件39）
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.logging import get_logger, get_request_id

logger = get_logger(__name__)


# -----------------------------------------------------------------------------
# 例外階層
# -----------------------------------------------------------------------------
class AppError(Exception):
    """アプリケーション例外の基底。

    Service 層はこれを投げ、Router は捕まえない。変換はハンドラが行う。
    """

    code: str = "INTERNAL_ERROR"
    http_status: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    message: str = "サーバ内部でエラーが発生しました。"

    def __init__(
        self,
        message: str | None = None,
        *,
        details: Any = None,
        code: str | None = None,
        http_status: int | None = None,
    ) -> None:
        self.message = message or self.message
        self.details = details
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        super().__init__(self.message)


class NotFoundError(AppError):
    code = "NOT_FOUND"
    http_status = status.HTTP_404_NOT_FOUND
    message = "対象が見つかりません。"


class ValidationError(AppError):
    code = "VALIDATION_ERROR"
    # 422 の定数名が Starlette 側で HTTP_422_UNPROCESSABLE_CONTENT へ改名され、
    # 旧名は非推奨警告を出す。どちらの版でも動くよう数値で書く。
    http_status = 422
    message = "入力内容を確認してください。"


class UnauthenticatedError(AppError):
    code = "UNAUTHENTICATED"
    http_status = status.HTTP_401_UNAUTHORIZED
    message = "ログインが必要です。"


class ForbiddenError(AppError):
    code = "FORBIDDEN"
    http_status = status.HTTP_403_FORBIDDEN
    message = "この操作を行う権限がありません。"


class MfaEnrollmentRequiredError(AppError):
    """管理者・編集者が MFA 未設定のまま特権操作をしようとしたとき。

    ログイン自体は許可する（MFA 設定画面へ入るため）。設定 API と
    /api/auth/me だけを許可し、それ以外の認証済み操作を止める。
    """

    code = "MFA_ENROLLMENT_REQUIRED"
    http_status = status.HTTP_403_FORBIDDEN
    message = (
        "管理者・編集者は MFA の設定が必要です。アカウント設定の「MFA設定」から登録してください。"
    )

    def __init__(self, *, setup_path: str = "/account/mfa") -> None:
        super().__init__(details={"mfa_enrollment_required": True, "setup_path": setup_path})


class ConflictError(AppError):
    """状態競合の基底（version 不一致・被参照・Dataset ビジー等）。"""

    code = "CONFLICT"
    http_status = status.HTTP_409_CONFLICT
    message = "現在の状態では実行できません。"


class VersionConflictError(ConflictError):
    code = "VERSION_CONFLICT"
    message = "他のユーザーによって更新されています。"


class ExternalServiceError(AppError):
    code = "EXTERNAL_SERVICE_ERROR"
    http_status = status.HTTP_502_BAD_GATEWAY
    message = "外部サービスとの通信に失敗しました。"


class ServiceUnavailableError(AppError):
    """処理を受け付けられない（例: キューへの送信に失敗した）。

    `HolidaySourceUnavailableError`（`holiday_service.py`）と同じ型を
    一般化したもの。利用者は同じ操作を後で再試行できる、という契約を示す
    （出荷レビュー P1-3）。
    """

    code = "SERVICE_UNAVAILABLE"
    http_status = status.HTTP_503_SERVICE_UNAVAILABLE
    message = "処理を受け付けられませんでした。しばらくしてから再度お試しください。"


# -----------------------------------------------------------------------------
# 応答の組み立て
# -----------------------------------------------------------------------------
def error_payload(code: str, message: str, details: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    if (request_id := get_request_id()) is not None:
        error["request_id"] = request_id
    return {"error": error}


def error_response(code: str, message: str, http_status: int, details: Any = None) -> JSONResponse:
    """エラー応答を組み立てる。

    **`details` を JSON 化できる形へ変換してから返す。** 409
    VERSION_CONFLICT は「現在のリソース全体」を載せる契約（API 設計 1-7）で、
    そこには `datetime` や `Decimal` が入る。素の `JSONResponse` は変換できず、
    **エラー応答を作る途中で 500 になる**（利用者から見ると 409 が消える）。
    """
    return JSONResponse(
        status_code=http_status,
        content=jsonable_encoder(error_payload(code, message, details)),
    )


# HTTP ステータス → 既定の code（FastAPI 内部が投げる HTTPException 用）
_STATUS_CODE_MAP: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "UPLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    502: "EXTERNAL_SERVICE_ERROR",
    503: "SERVICE_UNAVAILABLE",
    504: "GATEWAY_TIMEOUT",
}

_STATUS_MESSAGE_MAP: dict[int, str] = {
    400: "リクエストの内容が正しくありません。",
    401: "ログインが必要です。",
    403: "この操作を行う権限がありません。",
    404: "対象が見つかりません。",
    405: "このメソッドは許可されていません。",
    409: "現在の状態では実行できません。",
    413: "アップロードサイズが上限を超えています。",
    415: "対応していない形式です。",
    422: "入力内容を確認してください。",
    429: "リクエストが多すぎます。しばらく待って再試行してください。",
    500: "サーバ内部でエラーが発生しました。",
    502: "外部サービスとの通信に失敗しました。",
    503: "現在このサービスを利用できません。",
    504: "外部サービスの応答がタイムアウトしました。",
}


def register_exception_handlers(app: FastAPI) -> None:
    """すべての例外を統一形式へ変換する。"""

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        # 5xx は原因追跡が必要なのでスタックを残す。4xx は利用者起因なので情報のみ。
        if exc.http_status >= 500:
            logger.error(
                "application error: %s",
                exc.code,
                exc_info=exc,
                extra={"extra_fields": {"code": exc.code}},
            )
        else:
            logger.info(
                "client error: %s",
                exc.code,
                extra={"extra_fields": {"code": exc.code, "status": exc.http_status}},
            )
        return error_response(exc.code, exc.message, exc.http_status, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _request_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI 既定の形式を使わず、フィールド単位の details へ変換する。
        details = [
            {
                "field": ".".join(str(part) for part in err["loc"][1:]) or str(err["loc"][0]),
                "code": err["type"].upper(),
                "message": err["msg"],
            }
            for err in exc.errors()
        ]
        return error_response(
            "VALIDATION_ERROR",
            "入力内容を確認してください。",
            422,
            details,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODE_MAP.get(exc.status_code, "INTERNAL_ERROR")
        # HTTPException(detail=...) に文字列が入っていればそれを使う
        message = (
            exc.detail
            if isinstance(exc.detail, str) and exc.detail
            else _STATUS_MESSAGE_MAP.get(exc.status_code, "エラーが発生しました。")
        )
        return error_response(code, message, exc.status_code)

    @app.exception_handler(StaleDataError)
    async def _stale_data(_: Request, exc: StaleDataError) -> JSONResponse:
        # 楽観ロックの version 比較をすり抜けた同時更新。500 ではなく 409 に統一する。
        logger.info(
            "stale data conflict",
            extra={"extra_fields": {"error": type(exc).__name__}},
        )
        return error_response(
            "VERSION_CONFLICT",
            "他の利用者によって更新されています。最新の内容を確認してから再度お試しください。",
            status.HTTP_409_CONFLICT,
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        # 想定外の例外。詳細はログのみへ出し、応答は定型文にする（要件38）。
        logger.exception("unhandled exception", exc_info=exc)
        return error_response(
            "INTERNAL_ERROR",
            "サーバ内部でエラーが発生しました。管理者にリクエスト ID を伝えてください。",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
