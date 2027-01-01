"""SESクライアント(SMTPインターフェース)の単体テスト。

DBを使わない純粋なクライアントのテスト（`test_reinfolib.py` の
`ReinfolibClient` 単体テストと同じ型）。`smtp_factory` を fake に
差し替え、実際のネットワーク接続は行わない。
"""

from __future__ import annotations

import smtplib
from email.message import EmailMessage

import pytest

from app.integrations.email.ses_client import SesClient, SesUnavailableError


class _FakeSmtp:
    """`smtplib.SMTP` の代わり。`with` 文で使われる分だけ再現する。"""

    def __init__(self) -> None:
        self.started_tls = False
        self.logged_in: tuple[str, str] | None = None
        self.sent_message: EmailMessage | None = None

    def __enter__(self) -> _FakeSmtp:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def starttls(self) -> None:
        self.started_tls = True

    def login(self, username: str, password: str) -> None:
        self.logged_in = (username, password)

    def send_message(self, message: EmailMessage) -> None:
        self.sent_message = message


def test_send_email_uses_starttls_login_and_sends_message() -> None:
    fake = _FakeSmtp()
    client = SesClient(
        host="email-smtp.ap-northeast-1.amazonaws.com",
        port=587,
        username="smtp-user",
        password="smtp-pass",
        from_address="no-reply@example.jp",
        smtp_factory=lambda host, port, timeout: fake,
    )

    client.send_email(to_address="to@example.jp", subject="件名", body_text="本文")

    assert fake.started_tls is True
    assert fake.logged_in == ("smtp-user", "smtp-pass")
    assert fake.sent_message is not None
    assert fake.sent_message["To"] == "to@example.jp"
    assert fake.sent_message["From"] == "no-reply@example.jp"
    assert fake.sent_message["Subject"] == "件名"
    assert fake.sent_message.get_content().strip() == "本文"


def test_send_email_converts_connection_failure() -> None:
    def _raising_factory(host: str, port: int, timeout: float) -> smtplib.SMTP:
        raise smtplib.SMTPConnectError(421, "cannot connect")

    client = SesClient(
        host="email-smtp.ap-northeast-1.amazonaws.com",
        port=587,
        username="smtp-user",
        password="smtp-pass",
        from_address="no-reply@example.jp",
        smtp_factory=_raising_factory,
    )

    with pytest.raises(SesUnavailableError):
        client.send_email(to_address="to@example.jp", subject="件名", body_text="本文")


def test_send_email_converts_auth_failure() -> None:
    class _RejectingSmtp(_FakeSmtp):
        def login(self, username: str, password: str) -> None:
            raise smtplib.SMTPAuthenticationError(535, b"authentication failed")

    fake = _RejectingSmtp()
    client = SesClient(
        host="email-smtp.ap-northeast-1.amazonaws.com",
        port=587,
        username="smtp-user",
        password="wrong-pass",
        from_address="no-reply@example.jp",
        smtp_factory=lambda host, port, timeout: fake,
    )

    with pytest.raises(SesUnavailableError):
        client.send_email(to_address="to@example.jp", subject="件名", body_text="本文")
