"""MFAログインの一時チャレンジ。

ログインの1段目(パスワード検証)が終わってから2段目(TOTPコード検証)
までの間、**セッションをまだ発行せずに**「どのユーザーの続きなのか」を
覚えておく必要がある。ログイン往復の数分だけ生きればよい使い捨てデータ
であり、Redis に置く(`security/rate_limit.py` と同じ Redis クライアントを
流用する)。新規テーブル・Migrationを増やさずに済む。
"""

from __future__ import annotations

from typing import cast

from app.config import get_settings
from app.security.rate_limit import get_redis
from app.security.tokens import generate_token, hash_token

_KEY_PREFIX = "mfa-challenge:"


def create_challenge(user_id: int) -> str:
    """平文トークンを返す(呼び出し側からログイン応答としてのみ渡る)。"""
    token = generate_token()
    settings = get_settings()
    get_redis().setex(
        f"{_KEY_PREFIX}{hash_token(token)}",
        settings.mfa_challenge_ttl_minutes * 60,
        str(user_id),
    )
    return token


def resolve_challenge(token: str) -> int | None:
    # `redis-py` の型スタブは同期/非同期クライアント両対応のため `.get()` の
    # 返り値が `Awaitable` を含む Union になる。`get_redis()` は同期クライア
    # ントしか返さないため、実行時には常に `str | None`（session_repository.py
    # の `CursorResult` キャストと同じ理由）。
    value = cast("str | None", get_redis().get(f"{_KEY_PREFIX}{hash_token(token)}"))
    if value is None:
        return None
    return int(value)


def consume_challenge(token: str) -> bool:
    """challenge を原子的に取得・削除する。成功した呼び出しだけが True を得る。"""
    key = f"{_KEY_PREFIX}{hash_token(token)}"
    # Redis 6.2+ の GETDEL。取得と削除を 1 コマンドで行い、同時利用を防ぐ。
    value = cast("str | None", get_redis().getdel(key))
    return value is not None


def consume_totp_step(user_id: int, step: int, *, ttl_seconds: int) -> bool:
    """同じ TOTP タイムステップの再利用を防ぐ。初回だけ True。"""
    key = f"mfa-totp-used:{user_id}:{step}"
    return bool(get_redis().set(key, "1", nx=True, ex=max(int(ttl_seconds), 1)))
