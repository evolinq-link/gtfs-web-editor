"""パスワードハッシュのテスト（要件48）。"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.errors import ValidationError
from app.security.passwords import (
    hash_password,
    validate_password_strength,
    verify_password,
)


def test_hash_is_argon2id() -> None:
    """Argon2id であることをハッシュ文字列で確認する。

    bcrypt へうっかり戻ると 72 バイト打ち切りが復活するため、方式そのものを
    テストで固定する。
    """
    assert hash_password("correct-horse-battery").startswith("$argon2id$")


def test_hash_is_salted() -> None:
    """同じパスワードでも毎回違うハッシュになる。"""
    first = hash_password("same-password-here")
    second = hash_password("same-password-here")

    assert first != second


def test_verify_accepts_correct_password() -> None:
    password_hash = hash_password("correct-horse-battery")

    assert verify_password(password_hash, "correct-horse-battery") is True


def test_verify_rejects_wrong_password() -> None:
    password_hash = hash_password("correct-horse-battery")

    assert verify_password(password_hash, "correct-horse-batteri") is False


def test_verify_rejects_broken_hash_without_raising() -> None:
    """壊れたハッシュでも例外を投げずに False を返す。

    DB の値が壊れていた場合に 500 ではなく「認証失敗」として扱う。
    どちらの理由かを利用者へ伝えないことが重要（設計書 I-1）。
    """
    assert verify_password("not-a-hash", "anything") is False


def test_long_passphrase_is_not_truncated() -> None:
    """bcrypt の 72 バイト制限が無いことを確認する。

    73 バイト目以降だけが違うパスワードを区別できなければ、
    長いパスフレーズが黙って切られている。
    """
    base = "a" * 72
    password_hash = hash_password(base + "X")

    assert verify_password(password_hash, base + "X") is True
    assert verify_password(password_hash, base + "Y") is False


def test_short_password_is_rejected() -> None:
    with pytest.raises(ValidationError) as exc_info:
        validate_password_strength("short")

    assert exc_info.value.details[0]["code"] == "TOO_SHORT"


def test_minimum_length_password_is_accepted() -> None:
    # 既定は 12 文字
    validate_password_strength("123456789012")


def test_absurdly_long_password_is_rejected() -> None:
    """DoS 対策。1KiB を超える入力を弾く。"""
    with pytest.raises(ValidationError) as exc_info:
        validate_password_strength("a" * 2000)

    assert exc_info.value.details[0]["code"] == "TOO_LONG"


def test_default_argon2_parameters_are_reasonable() -> None:
    """既定パラメータが弱すぎないことを宣言された既定値で確認する。

    テストでは速度のため環境変数で弱くしているため（conftest）、
    実行時の設定値ではなくモデルの既定値そのものを見る。
    """
    fields = Settings.model_fields

    assert fields["argon2_memory_mib"].default >= 32
    assert fields["argon2_time_cost"].default >= 2
    assert fields["password_min_length"].default >= 12
    assert fields["login_max_attempts"].default <= 10
