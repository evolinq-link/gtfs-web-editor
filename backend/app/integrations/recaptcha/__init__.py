"""Google reCAPTCHA v2 検証。`app/integrations/reinfolib/__init__.py` と同じ形。

**未構成でもアプリは正常に動く。** ログイン・サインアップ要求・パスワード
リセット要求のいずれもreCAPTCHAを要求しなくなるだけ（`app/api/routers/auth.py`
の `_verify_recaptcha` が `recaptcha_configured` を先に見る）。
"""

from __future__ import annotations

from functools import lru_cache

from app.config import get_settings
from app.integrations.recaptcha.client import (
    RecaptchaClient,
    RecaptchaNotConfiguredError,
    RecaptchaVerificationFailedError,
)


@lru_cache(maxsize=1)
def get_recaptcha_client() -> RecaptchaClient:
    settings = get_settings()
    if not settings.recaptcha_configured:
        raise RecaptchaNotConfiguredError()
    return RecaptchaClient(
        secret_key=settings.recaptcha_secret_key, timeout=settings.recaptcha_timeout
    )


def reset_recaptcha_client() -> None:
    """テストと設定変更のため。"""
    get_recaptcha_client.cache_clear()


__all__ = [
    "RecaptchaClient",
    "RecaptchaNotConfiguredError",
    "RecaptchaVerificationFailedError",
    "get_recaptcha_client",
    "reset_recaptcha_client",
]
