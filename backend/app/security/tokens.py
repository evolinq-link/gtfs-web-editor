"""トークンの生成とハッシュ。

セッショントークンは **平文を DB へ保存しない**（設計書 E-2 / I-1）。
Cookie に入る値は利用者のブラウザにしか存在せず、DB には SHA-256 だけを持つ。

セッショントークンに HMAC ではなく SHA-256 を使う理由: トークンは 256bit の
ランダム値であり、辞書攻撃の対象になる「低エントロピーな秘密」ではない。
総当たりが不可能なため、パスワードのような遅いハッシュも salt も不要である。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

# 32 バイト = 256bit。token_urlsafe は約 43 文字の文字列を返す。
TOKEN_BYTES = 32


def generate_token() -> str:
    """URL セーフなランダムトークン。セッションと CSRF の両方で使う。"""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """DB 保存用のハッシュ。64 文字の 16 進文字列。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(a: str, b: str) -> bool:
    """タイミング攻撃に配慮した比較。CSRF の double-submit 検証で使う。"""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
