"""AWS SES(SMTPインターフェース)によるメール送信(パスワードリセット)。

`app/integrations/reinfolib/__init__.py` と同じ形にしている。**未構成でも
アプリは正常に動く**(設計書 H-1 と同じ考え方)。管理者による手動パスワード
リセット(`POST /api/users/{id}/password`)はこれに依存しない。
"""

from __future__ import annotations

from functools import lru_cache

from app.config import get_settings
from app.integrations.email.ses_client import (
    SesClient,
    SesNotConfiguredError,
    SesUnavailableError,
)


@lru_cache(maxsize=1)
def get_ses_client() -> SesClient:
    settings = get_settings()
    if not settings.ses_configured:
        raise SesNotConfiguredError()
    return SesClient(
        host=settings.ses_smtp_host,
        port=settings.ses_smtp_port,
        username=settings.ses_smtp_username,
        password=settings.ses_smtp_password,
        from_address=settings.ses_from_address,
        timeout=settings.ses_smtp_timeout,
    )


def reset_ses_client() -> None:
    """テストと設定変更のため。"""
    get_ses_client.cache_clear()


__all__ = [
    "SesClient",
    "SesNotConfiguredError",
    "SesUnavailableError",
    "get_ses_client",
    "reset_ses_client",
]
