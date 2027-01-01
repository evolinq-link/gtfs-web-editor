"""GTFS の取り込みで発生する例外。

すべて `AppError` を継承し、統一エラー応答（要件38）へそのまま乗る。
Job の `error_code` にも同じコードが入るため、利用者へ見せる文言と
機械可読なコードが 1 箇所で決まる。
"""

from __future__ import annotations

from typing import Any

from app.errors import AppError


class ArchiveUnsafeError(AppError):
    """ZIP が安全でない（ZIP Slip / Bomb / エントリ数超過など）。

    `details.reason` に機械可読な理由を入れる。UI はこれを見て
    「不要なファイルを除いてから再アップロード」等の具体的な対処を示す。
    """

    code = "ARCHIVE_UNSAFE"
    http_status = 422
    message = "ZIP ファイルを安全に読み取れません。"

    def __init__(self, reason: str, message: str, **context: Any) -> None:
        super().__init__(message, details={"reason": reason, **context})


class UnsupportedMediaTypeError(AppError):
    code = "UNSUPPORTED_MEDIA_TYPE"
    http_status = 415
    message = "ZIP ファイルではありません。"


class UploadTooLargeError(AppError):
    code = "UPLOAD_TOO_LARGE"
    http_status = 413
    message = "アップロードできるサイズを超えています。"

    def __init__(self, limit_bytes: int, actual_bytes: int | None = None) -> None:
        super().__init__(
            f"アップロードできるのは {limit_bytes // (1024 * 1024)}MB までです。",
            details={"limit_bytes": limit_bytes, "actual_bytes": actual_bytes},
        )


class UrlNotAllowedError(AppError):
    """SSRF 検証で拒否した（設計書 I-4）。"""

    code = "URL_NOT_ALLOWED"
    http_status = 422
    message = "この URL からは取得できません。"

    def __init__(self, reason: str, message: str, **context: Any) -> None:
        super().__init__(message, details={"reason": reason, **context})


class DownloadFailedError(AppError):
    code = "DOWNLOAD_FAILED"
    http_status = 502
    message = "URL からの取得に失敗しました。"

    def __init__(self, message: str, **context: Any) -> None:
        super().__init__(message, details=context or None)


class GtfsParseError(AppError):
    """CSV として解釈できない。

    行単位の不正は Validation の指摘として扱い、この例外は
    「ファイル全体が読めない」場合に限る。
    """

    code = "GTFS_PARSE_ERROR"
    http_status = 422
    message = "GTFS ファイルを解析できません。"

    def __init__(
        self,
        message: str,
        *,
        filename: str | None = None,
        line_number: int | None = None,
    ) -> None:
        super().__init__(
            message,
            details={"filename": filename, "line_number": line_number},
        )
