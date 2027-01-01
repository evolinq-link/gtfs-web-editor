"""構造化ログ。

要件39 が求めるもの:
  - Timestamp / Level / Request ID / User ID / Endpoint / Error を追跡できる
  - Password / JWT / Authorization ヘッダ等の秘密情報をログへ出さない

Request ID と User ID は ContextVar で持ち回す。ログ呼び出し側が毎回渡す設計に
すると必ず抜けるため、フォーマッタが暗黙に拾う。
"""

from __future__ import annotations

import json
import logging
import re
import sys
import uuid
from contextvars import ContextVar
from typing import Any

# -----------------------------------------------------------------------------
# リクエスト単位のコンテキスト
# -----------------------------------------------------------------------------
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_var: ContextVar[int | None] = ContextVar("user_id", default=None)
endpoint_var: ContextVar[str | None] = ContextVar("endpoint", default=None)


def new_request_id() -> str:
    """短く読み書きしやすい ID。利用者へ提示してログと突合するために使う。"""
    return uuid.uuid4().hex[:26].upper()


def get_request_id() -> str | None:
    return request_id_var.get()


# -----------------------------------------------------------------------------
# 秘密情報のマスク
# -----------------------------------------------------------------------------
_SENSITIVE_KEY_PATTERN = re.compile(
    r"(password|passwd|secret|token|authorization|cookie|api[_-]?key|session|credential)",
    re.IGNORECASE,
)

_MASK = "***REDACTED***"

# DSN 内のパスワード（postgresql://user:password@host/db）
_DSN_PASSWORD_PATTERN = re.compile(r"(?<=://)([^:/@\s]+):([^@/\s]+)(?=@)")


def mask_value(value: Any) -> Any:
    """値の中に含まれる秘密情報を潰す。dict / list は再帰的に処理する。"""
    if isinstance(value, dict):
        return {
            key: (_MASK if _SENSITIVE_KEY_PATTERN.search(str(key)) else mask_value(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [mask_value(item) for item in value]
    if isinstance(value, str):
        return _DSN_PASSWORD_PATTERN.sub(r"\1:" + _MASK, value)
    return value


class SensitiveDataFilter(logging.Filter):
    """メッセージと extra から秘密情報を除く最後の砦。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _DSN_PASSWORD_PATTERN.sub(r"\1:" + _MASK, record.msg)
        if isinstance(record.args, dict):
            record.args = mask_value(record.args)
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            record.extra_fields = mask_value(extra)
        return True


# -----------------------------------------------------------------------------
# フォーマッタ
# -----------------------------------------------------------------------------
_RESERVED_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
        "extra_fields",
    }
)


class JsonFormatter(logging.Formatter):
    """本番用。1 行 1 JSON。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            # フォーマッタ側でもマスクする。SensitiveDataFilter を付け忘れた
            # ハンドラが 1 つでもあれば資格情報が漏れるため、出力の最終地点で
            # 必ず通す（要件39）。
            "message": mask_value(record.getMessage()),
        }

        if (request_id := request_id_var.get()) is not None:
            payload["request_id"] = request_id
        if (user_id := user_id_var.get()) is not None:
            payload["user_id"] = user_id
        if (endpoint := endpoint_var.get()) is not None:
            payload["endpoint"] = endpoint

        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(mask_value(extra))

        # logger.info("...", extra={"foo": 1}) 形式も拾う
        for key, value in record.__dict__.items():
            if key not in _RESERVED_ATTRS and not key.startswith("_"):
                payload.setdefault(key, mask_value(value))

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
    """開発用。人間が読む前提で 1 行に詰める。"""

    def format(self, record: logging.LogRecord) -> str:
        base = (
            f"{self.formatTime(record, '%H:%M:%S')} "
            f"{record.levelname:<7} "
            f"{record.name:<28} "
            f"{mask_value(record.getMessage())}"
        )
        if (request_id := request_id_var.get()) is not None:
            base += f"  [req {request_id[:8]}]"
        if (user_id := user_id_var.get()) is not None:
            base += f"  [user {user_id}]"

        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict) and extra:
            rendered = " ".join(f"{k}={v}" for k, v in mask_value(extra).items())
            base += f"  {rendered}"

        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


# -----------------------------------------------------------------------------
def configure_logging(level: str = "INFO", fmt: str = "console") -> None:
    """ルートロガーを構成する。プロセス起動時に 1 回だけ呼ぶ。"""
    formatter: logging.Formatter = JsonFormatter() if fmt == "json" else ConsoleFormatter()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    handler.addFilter(SensitiveDataFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    # uvicorn / celery / sqlalchemy の重複出力を抑える
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "celery", "celery.app.trace"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True

    # アクセスログは自前のミドルウェアで出すため uvicorn の分は落とす
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
