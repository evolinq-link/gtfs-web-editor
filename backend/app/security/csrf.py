"""CSRF 対策（要件48 / 設計書 I-1 / API 設計 1-4）。

方式は double-submit cookie + Origin 検証。

  1. ログイン時に CSRF トークンを発行し、**HttpOnly でない** Cookie に入れる
  2. 状態変更リクエストは同じ値を `X-CSRF-Token` ヘッダにも付ける
  3. サーバは Cookie とヘッダの一致を検証する

JS から読める Cookie に秘密を置くのは一見危険だが、CSRF が防ぐのは
「攻撃者のサイトから利用者のブラウザ経由でリクエストさせる」攻撃である。
攻撃者は別オリジンから Cookie を読めないため、ヘッダに正しい値を入れられない。

**ミドルウェアとして実装する。** 依存性（Depends）にすると、新しいエンドポイントで
付け忘れたときに静かに無防備になる。ミドルウェアなら既定で全経路が守られ、
除外はホワイトリストとして明示的に書くことになる。
"""

from __future__ import annotations

from urllib.parse import urlsplit

from starlette.requests import Request

from app.config import get_settings
from app.errors import AppError
from app.logging import get_logger
from app.security.tokens import tokens_equal

logger = get_logger(__name__)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

# CSRF 検証を免除するパス。
# ログインは「セッションがまだ無い」ため double-submit が成立しない。
# 代わりに Origin / Sec-Fetch-Site の検証だけを課す。
# パスワードリセットの要求・完了、MFAログインの2段目も同じ理由
# （未ログイン前提のエンドポイント）。「セッションCookieが無ければ暗黙に
# スキップされる」挙動に頼らず、pre-auth なエンドポイントだと明示する。
EXEMPT_PATHS = frozenset(
    {
        "/api/auth/login",
        "/api/auth/login/mfa",
        "/api/auth/password-reset/request",
        "/api/auth/password-reset/confirm",
        "/api/auth/signup/request",
        "/api/auth/signup/confirm",
    }
)


class CsrfError(AppError):
    code = "CSRF_FAILED"
    http_status = 403
    message = "リクエストの検証に失敗しました。ページを再読み込みしてから操作してください。"


def _same_origin(request: Request) -> bool:
    """Origin ヘッダがリクエスト先と一致するか。

    Origin が無いリクエスト（同一オリジンの GET など、古いブラウザの一部 POST）は
    Referer で代替し、どちらも無ければ「判定不能」として True を返す。
    ここで False にすると、curl や社内ツールからの正当な呼び出しを全て塞いでしまう。
    CSRF の主防御は double-submit であり、Origin 検証は補助である。
    """
    origin = request.headers.get("origin")
    if origin is None:
        referer = request.headers.get("referer")
        if referer is None:
            return True
        origin = referer

    parsed = urlsplit(origin)
    if not parsed.netloc:
        return False

    # リバースプロキシ配下では Host ヘッダが公開ホスト名になる。
    expected_host = request.headers.get("host")
    return parsed.netloc == expected_host


def verify_csrf(request: Request) -> None:
    """状態変更リクエストの CSRF 検証。問題があれば CsrfError。"""
    if request.method in SAFE_METHODS:
        return

    settings = get_settings()
    path = request.url.path

    # Sec-Fetch-Site はブラウザが付ける。cross-site なら無条件で拒否する。
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site == "cross-site":
        logger.warning("csrf: cross-site request rejected", extra={"extra_fields": {"path": path}})
        raise CsrfError()

    if not _same_origin(request):
        logger.warning(
            "csrf: origin mismatch",
            extra={
                "extra_fields": {
                    "path": path,
                    "origin": request.headers.get("origin"),
                    "host": request.headers.get("host"),
                }
            },
        )
        raise CsrfError()

    if path in EXEMPT_PATHS:
        # ログイン等。Origin 検証まででよい。
        return

    session_cookie = request.cookies.get(settings.session_cookie_name)
    if session_cookie is None:
        # 未認証のリクエストは CSRF の保護対象ではない（奪えるセッションが無い）。
        # 認可は各エンドポイントの依存性が 401 として弾く。
        return

    cookie_token = request.cookies.get(settings.csrf_cookie_name)
    header_token = request.headers.get(settings.csrf_header_name)

    if not cookie_token or not header_token:
        logger.warning(
            "csrf: token missing",
            extra={
                "extra_fields": {
                    "path": path,
                    "has_cookie": bool(cookie_token),
                    "has_header": bool(header_token),
                }
            },
        )
        raise CsrfError()

    if not tokens_equal(cookie_token, header_token):
        logger.warning("csrf: token mismatch", extra={"extra_fields": {"path": path}})
        raise CsrfError()
