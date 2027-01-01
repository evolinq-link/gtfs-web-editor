"""Google reCAPTCHA v2（チェックボックス）検証。

未ログイン向けエンドポイント（ログイン・サインアップ要求・パスワード
リセット要求）のスパム対策。`app/integrations/reinfolib/client.py` と同じ形
（`httpx` を同期で呼ぶ薄いラッパ）だが、**Google側の通信エラーは例外にせず
`None` を返す**点が異なる。呼び出し側（`app/api/routers/auth.py`）が
fail open（検証をスキップして通す）を選べるようにするためで、
`security/rate_limit.py` が Redis 障害時に認証を止めないのと同じ理由
（可用性 > 対策の完全性）。一方、トークンが実際に不正・期限切れ
（`success: false`）なら明確に `False` を返し、呼び出し側が拒否する。
"""

from __future__ import annotations

from typing import Any

import httpx

from app.errors import AppError
from app.logging import get_logger

logger = get_logger(__name__)

VERIFY_URL = "https://www.google.com/recaptcha/api/siteverify"


class RecaptchaNotConfiguredError(AppError):
    code = "RECAPTCHA_NOT_CONFIGURED"
    http_status = 409
    message = "reCAPTCHA検証は無効化されています(未設定)。"


class RecaptchaVerificationFailedError(AppError):
    """トークンが不正・期限切れ・未入力。対策そのものが働いた結果。"""

    code = "RECAPTCHA_FAILED"
    http_status = 400
    message = "認証チェックに失敗しました。もう一度お試しください。"


class RecaptchaClient:
    """1回ぶんのトークン検証を行う薄いラッパ。"""

    def __init__(self, *, secret_key: str, timeout: float = 10.0) -> None:
        self._secret_key = secret_key
        self._timeout = timeout

    def verify(self, token: str, *, remote_ip: str | None) -> bool | None:
        """`True`/`False` は検証結果。`None` はGoogle側に到達できなかった
        (通信エラー・タイムアウト・応答が解釈できない)ことを意味し、
        呼び出し側がフェイルオープンの判断をする材料になる。
        """
        if not token:
            return False

        params: dict[str, Any] = {"secret": self._secret_key, "response": token}
        if remote_ip:
            params["remoteip"] = remote_ip

        try:
            response = httpx.post(VERIFY_URL, data=params, timeout=self._timeout)
        except httpx.HTTPError as exc:
            logger.warning(
                "recaptcha request failed", extra={"extra_fields": {"error": type(exc).__name__}}
            )
            return None

        if response.status_code >= 400:
            logger.warning(
                "recaptcha server error",
                extra={"extra_fields": {"status": response.status_code}},
            )
            return None

        try:
            payload = response.json()
        except ValueError:
            logger.warning("recaptcha response is not JSON")
            return None

        if not isinstance(payload, dict):
            return None

        return bool(payload.get("success"))


__all__ = [
    "VERIFY_URL",
    "RecaptchaClient",
    "RecaptchaNotConfiguredError",
    "RecaptchaVerificationFailedError",
]
