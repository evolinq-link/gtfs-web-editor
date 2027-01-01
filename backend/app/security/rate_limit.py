"""レート制限（要件48 / API 設計 14章）。

Redis のカウンタで実装する。プロセス内カウンタにしないのは、backend が
`--workers 4` で動く本番構成では 4 プロセスが別々に数えてしまうためである。

Redis へ到達できない場合は **制限せず通す**。認証基盤が Redis 障害で全面停止
するのは、レート制限の不在よりも影響が大きい。ただし警告ログを必ず出す。
"""

from __future__ import annotations

import redis

from app.config import get_settings
from app.errors import AppError
from app.logging import get_logger

logger = get_logger(__name__)


class RateLimitedError(AppError):
    code = "RATE_LIMITED"
    http_status = 429
    message = "リクエストが多すぎます。しばらく待ってから再試行してください。"

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(details={"retry_after_seconds": retry_after_seconds})


_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            get_settings().redis_url,
            socket_connect_timeout=2,
            socket_timeout=2,
            decode_responses=True,
        )
    return _client


def reset_redis_client() -> None:
    """テストとプロセス終了時に使う。"""
    global _client
    if _client is not None:
        _client.close()
    _client = None


def check_rate_limit(key: str, *, limit: int, window_seconds: int) -> None:
    """`key` に対する試行を数え、`limit` を超えていれば例外。

    INCR と EXPIRE をパイプラインで実行する。最初の INCR のときだけ EXPIRE を
    設定するため、ウィンドウは「最初の試行からの固定窓」になる。
    """
    try:
        client = get_redis()
        pipeline = client.pipeline()
        pipeline.incr(key)
        pipeline.ttl(key)
        count, ttl = pipeline.execute()

        if ttl < 0:
            client.expire(key, window_seconds)
            ttl = window_seconds

        if int(count) > limit:
            raise RateLimitedError(retry_after_seconds=max(int(ttl), 1))
    except redis.RedisError as exc:
        logger.warning("rate limit check skipped: redis unavailable (%s)", type(exc).__name__)


def clear_rate_limit(key: str) -> None:
    """成功時にカウンタを消す。

    ログイン成功で失敗カウントを消すのは、正当な利用者が「同じ IP から何度も
    ログインする」ことで制限に達しないようにするため。
    """
    try:
        get_redis().delete(key)
    except redis.RedisError as exc:
        logger.warning("rate limit reset failed: %s", type(exc).__name__)


def login_rate_limit_key(username: str, ip_address: str | None) -> str:
    """ログイン試行のキー。

    `username` にはユーザー名・メールアドレスのどちらも入りうる
    （`auth_service.login` 参照）。入力された生の文字列と IP の**組**で数える。
    identifier 単位だけだと、攻撃者が 1 つのアカウントを狙って正当な利用者を
    ロックアウトできてしまう（DoS）。IP 単位だけだと NAT 配下の複数利用者が
    巻き込まれる。
    """
    return f"ratelimit:login:{username.lower()}:{ip_address or 'unknown'}"


def password_reset_rate_limit_key(email: str, ip_address: str | None) -> str:
    """パスワードリセット要求のキー。`login_rate_limit_key` と同じ理由で
    email と IP の組で数える（1 つのメールアドレスへ送りつけての迷惑行為、
    および SES の送信枠の浪費を防ぐ）。
    """
    return f"ratelimit:password-reset:{email.lower()}:{ip_address or 'unknown'}"


def signup_rate_limit_key(email: str, ip_address: str | None) -> str:
    """オンラインサインアップ要求のキー。`password_reset_rate_limit_key` と
    同じ理由（1つのメールアドレスへの迷惑行為・送信枠の浪費を防ぐ）。
    """
    return f"ratelimit:signup:{email.lower()}:{ip_address or 'unknown'}"


def mfa_verify_rate_limit_key(user_id: int, ip_address: str | None) -> str:
    """MFAコード検証のキー。TOTPの6桁は総当たり空間が狭い（100万通り）ため、
    レート制限が実質的な主防御になる。`challenge_token` は1回のログインでしか
    使わないため、user_id と IP の組で数える（`login_rate_limit_key` と同じ形）。
    """
    return f"ratelimit:mfa-verify:{user_id}:{ip_address or 'unknown'}"
