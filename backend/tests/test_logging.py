"""ログの秘密情報マスクのテスト（要件39）。

「Password / JWT / Authorization をログへ出さない」を実装で担保していることを
固定する。ここが崩れると、事故があってから気付く種類の問題になる。
"""

from __future__ import annotations

import json
import logging

from app.logging import JsonFormatter, mask_value, request_id_var


def _format(record: logging.LogRecord) -> dict[str, object]:
    return json.loads(JsonFormatter().format(record))


def _record(msg: str, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=(),
        exc_info=None,
    )
    if extra:
        record.extra_fields = extra  # type: ignore[attr-defined]
    return record


def test_sensitive_keys_are_masked() -> None:
    masked = mask_value(
        {
            "username": "admin",
            "password": "hunter2",
            "Authorization": "Bearer abc",
            "api_key": "k",
            "session_token": "s",
        }
    )

    assert masked["username"] == "admin"
    assert masked["password"] == "***REDACTED***"
    assert masked["Authorization"] == "***REDACTED***"
    assert masked["api_key"] == "***REDACTED***"
    assert masked["session_token"] == "***REDACTED***"


def test_nested_structures_are_masked() -> None:
    masked = mask_value({"outer": {"list": [{"secret": "x", "keep": "y"}]}})

    assert masked["outer"]["list"][0]["secret"] == "***REDACTED***"
    assert masked["outer"]["list"][0]["keep"] == "y"


def test_dsn_password_is_masked_in_plain_strings() -> None:
    """DSN をそのままログに出しても資格情報が残らない。"""
    masked = mask_value("postgresql+psycopg://gtfs:s3cr3t@postgres:5432/gtfs")

    assert "s3cr3t" not in masked
    assert "gtfs:***REDACTED***@postgres" in masked


def test_dsn_in_log_message_is_masked() -> None:
    payload = _format(_record("connecting to postgresql+psycopg://gtfs:s3cr3t@postgres:5432/gtfs"))

    assert "s3cr3t" not in payload["message"]


def test_extra_fields_are_masked_in_output() -> None:
    payload = _format(_record("login attempt", username="admin", password="hunter2"))

    assert payload["username"] == "admin"
    assert payload["password"] == "***REDACTED***"


def test_request_id_is_picked_up_from_context() -> None:
    token = request_id_var.set("ABC123")
    try:
        payload = _format(_record("hello"))
    finally:
        request_id_var.reset(token)

    assert payload["request_id"] == "ABC123"


def test_json_output_is_single_line() -> None:
    formatted = JsonFormatter().format(_record("multi\nline"))

    assert formatted.count("\n") == 0
