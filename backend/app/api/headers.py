"""ダウンロード応答の共通ヘッダ。

Starlette はヘッダ値を Latin-1 で符号化するため、日本語や引用符を含むファイル名を
そのまま埋め込むと失敗したりヘッダ注入になったりする。RFC 6266 に沿って
ASCII のフォールバック名と UTF-8 の ``filename*`` を併記する。
"""

from __future__ import annotations

from urllib.parse import quote


def _strip_control_chars(value: str) -> str:
    return "".join(
        char
        for char in value
        if ord(char) >= 32 and ord(char) != 127 and not (0x80 <= ord(char) <= 0x9F)
    )


def attachment_disposition(filename: str) -> str:
    """``attachment; filename="<ASCII>"; filename*=UTF-8''<percent-encoded>`` を返す。"""
    ascii_name = "".join(
        char if char.isascii() and (char.isalnum() or char in "._-") else "_" for char in filename
    )
    if not ascii_name:
        ascii_name = "download"
    cleaned = _strip_control_chars(filename) or ascii_name
    encoded = quote(cleaned, safe="")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"


__all__ = ["attachment_disposition"]
