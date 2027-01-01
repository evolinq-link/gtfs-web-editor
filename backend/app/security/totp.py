"""MFA(TOTP)。RFC 6238 の生成・検証は `pyotp` に任せる。

シークレットは平文のまま DB へ置かない。ログインのたびに復号して
検証する必要がある(パスワードや復旧コードと違い、**一方向ハッシュでは
検証できない**)ため、`security/tokens.py` のハッシュとは別に、可逆な
暗号化(Fernet)を使う。
"""

from __future__ import annotations

import hmac
import time

import pyotp
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings
from app.errors import AppError
from app.security.encryption import fernet_from


class InvalidMfaSecretError(AppError):
    code = "INTERNAL_ERROR"
    http_status = 500
    message = "MFAの設定を読み取れませんでした。"


def generate_secret() -> str:
    """Base32 のランダムシークレット(`pyotp` の既定と同じ 160bit)。"""
    return pyotp.random_base32()


def provisioning_uri(secret: str, *, email: str) -> str:
    """認証アプリの QR コードに使う `otpauth://` URI。

    QR 画像そのものはフロントで描画する(バックエンドに Pillow 等の重い
    依存を持ち込まない)。
    """
    settings = get_settings()
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=settings.app_name)


def verify_code_step(secret: str, code: str) -> int | None:
    """検証できたら一致した TOTP のタイムステップを返す。失敗なら None。"""
    settings = get_settings()
    totp = pyotp.TOTP(secret)
    interval = totp.interval
    current_step = int(time.time()) // interval
    for offset in range(-settings.mfa_totp_window, settings.mfa_totp_window + 1):
        step = current_step + offset
        expected = totp.at(step * interval)
        if hmac.compare_digest(expected, code):
            return step
    return None


def verify_code(secret: str, code: str) -> bool:
    return verify_code_step(secret, code) is not None


def _fernet() -> Fernet:
    return fernet_from(get_settings().mfa_encryption_key)


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        # `mfa_encryption_key` を変更した後に古い暗号文が残っている等、
        # 運用ミス以外では起こらない想定。復号できないシークレットで
        # ログインを続けさせるより、原因が分かるエラーで止める。
        raise InvalidMfaSecretError() from exc
