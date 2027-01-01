"""AWS SES SMTPインターフェース Client。

AWS APIキー(アクセスキー/シークレットキー)ではなく、**SESが発行するSMTP専用の
ユーザー名/パスワード**で認証する(IAMのアクセスキーとは別物。SESコンソールの
「SMTP settings」から発行する)。標準の SMTP + STARTTLS のみで完結するため、
`boto3`(AWS SDK)は不要 — 標準ライブラリの `smtplib` だけで足りる。

`app/integrations/reinfolib/client.py` と同じ「薄いラッパー + ドメイン例外へ
変換」の型。テストでは `smtp_factory` を差し替える(`ReinfolibClient` が
`httpx.get` を差し替えられるのと同じ考え方)。
"""

from __future__ import annotations

import smtplib
from collections.abc import Callable
from email.message import EmailMessage
from types import TracebackType
from typing import Protocol

from app.errors import AppError
from app.logging import get_logger

logger = get_logger(__name__)


class SmtpConnection(Protocol):
    """`SesClient` が実際に使う分だけの `smtplib.SMTP` インターフェース。

    `smtplib.SMTP` を直接型として要求すると、テストの fake（実際には
    ソケット接続しない）を渡せなくなる。構造的部分型(Protocol)にすることで、
    本物の `smtplib.SMTP` とテストの fake の両方を受け付ける。
    """

    def __enter__(self) -> SmtpConnection: ...
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None: ...
    def starttls(self) -> object: ...
    def login(self, username: str, password: str) -> object: ...
    def send_message(self, message: EmailMessage) -> object: ...


SmtpFactory = Callable[[str, int, float], SmtpConnection]


def _default_smtp_factory(host: str, port: int, timeout: float) -> SmtpConnection:
    return smtplib.SMTP(host, port, timeout=timeout)


class SesUnavailableError(AppError):
    code = "SES_UNAVAILABLE"
    http_status = 502
    message = "メールの送信に失敗しました。"


class SesNotConfiguredError(AppError):
    code = "MAIL_NOT_CONFIGURED"
    http_status = 503
    message = "この機能は現在利用できません(メール送信が未設定です)。"


class SesClient:
    """1通ずつ送るだけの薄いラッパー。バルク送信は扱わない。

    呼び出しごとに接続を開いて閉じる(コネクションを保持し続けない)。
    メール送信の頻度は低く、都度接続のコストより持ち回しの複雑さの方が
    大きいため。
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        from_address: str,
        timeout: float = 30.0,
        smtp_factory: SmtpFactory = _default_smtp_factory,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._from_address = from_address
        self._timeout = timeout
        # テストで fake を注入するための差し替え口
        self._smtp_factory = smtp_factory

    def send_email(self, *, to_address: str, subject: str, body_text: str) -> None:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self._from_address
        message["To"] = to_address
        message.set_content(body_text)

        try:
            with self._smtp_factory(self._host, self._port, self._timeout) as smtp:
                smtp.starttls()
                smtp.login(self._username, self._password)
                smtp.send_message(message)
        except (smtplib.SMTPException, OSError) as exc:
            # 宛先メールアドレスは個人情報なのでログへ出さない
            logger.warning(
                "ses send_email failed", extra={"extra_fields": {"error": type(exc).__name__}}
            )
            raise SesUnavailableError() from exc


__all__ = ["SesClient", "SesNotConfiguredError", "SesUnavailableError", "SmtpFactory"]
