"""パスワードハッシュ（要件48 / 設計書 I-1）。

Argon2id を使う。bcrypt を選ばない理由:
  - bcrypt は入力を 72 バイトで打ち切る。長いパスフレーズが黙って切られる
  - Argon2 はメモリ困難関数であり、GPU による総当たりに強い

パラメータは設定から読む。マシンの性能に応じて調整できるようにするためで、
ハッシュ文字列自体にパラメータが埋め込まれるため、後から変更しても既存の
ハッシュは検証できる（`needs_rehash` で段階的に移行する）。
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import get_settings
from app.errors import ValidationError


def _hasher() -> PasswordHasher:
    settings = get_settings()
    return PasswordHasher(
        time_cost=settings.argon2_time_cost,
        memory_cost=settings.argon2_memory_kib,
        parallelism=settings.argon2_parallelism,
    )


def hash_password(password: str) -> str:
    return _hasher().hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """照合。失敗の理由（不一致 / ハッシュ壊れ）を呼び出し側へ伝えない。

    ログイン応答で理由を区別すると、アカウントの存在有無やデータ破損の有無を
    推測させる材料になる。
    """
    try:
        return _hasher().verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """設定変更でパラメータが強くなった場合に True。

    ログイン成功時にこれを見て再ハッシュすることで、パラメータ変更を
    利用者に気付かせずに反映できる。
    """
    try:
        return _hasher().check_needs_rehash(password_hash)
    except InvalidHashError:
        # 解釈できないハッシュは作り直すべき
        return True


def validate_password_strength(password: str) -> None:
    """パスワードの最低要件。満たさなければ ValidationError。

    複雑さ要件（記号必須など）は課さない。長さのほうが効果が大きく、複雑さ要件は
    「Password1!」のような推測しやすい値を誘発するという知見が定着している。
    """
    settings = get_settings()
    min_length = settings.password_min_length

    if len(password) < min_length:
        raise ValidationError(
            f"パスワードは {min_length} 文字以上にしてください。",
            details=[
                {
                    "field": "password",
                    "code": "TOO_SHORT",
                    "message": f"{min_length} 文字以上必要です（現在 {len(password)} 文字）。",
                }
            ],
        )

    # Argon2 の入力上限（実装上は無制限だが、DoS を避けるため上限を設ける）
    if len(password.encode("utf-8")) > 1024:
        raise ValidationError(
            "パスワードが長すぎます。",
            details=[
                {
                    "field": "password",
                    "code": "TOO_LONG",
                    "message": "1024 バイト以内にしてください。",
                }
            ],
        )
