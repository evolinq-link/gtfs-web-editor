"""経路探索エンジン(GraphHopper)の API キー。利用者ごとの設定。

MFAシークレットと同じ理由（`security/totp.py` 参照 — あとで平文が必要に
なる。ここでは外部 API への送信のため）で、一方向ハッシュではなく可逆な
暗号化(Fernet)を使う。鍵は `MFA_ENCRYPTION_KEY` を流用する（新たに秘密を
1つ増やして運用の手間を増やさないため。MFA専用ではなく、この種の小さな
秘密値をまとめて暗号化するアプリ共通の鍵として扱う）。
"""

from __future__ import annotations

from cryptography.fernet import InvalidToken

from app.config import get_settings
from app.errors import AppError
from app.security.encryption import fernet_from


class InvalidRoutingApiKeyError(AppError):
    code = "INTERNAL_ERROR"
    http_status = 500
    message = "経路探索エンジンの API キーを読み取れませんでした。"


def encrypt_api_key(api_key: str) -> str:
    fernet = fernet_from(get_settings().mfa_encryption_key)
    return fernet.encrypt(api_key.encode("utf-8")).decode("utf-8")


def decrypt_api_key(ciphertext: str) -> str:
    fernet = fernet_from(get_settings().mfa_encryption_key)
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        # `MFA_ENCRYPTION_KEY` を変更した後に古い暗号文が残っている等、
        # 運用ミス以外では起こらない想定（`totp.py::decrypt_secret` と同じ）。
        raise InvalidRoutingApiKeyError() from exc


__all__ = ["InvalidRoutingApiKeyError", "decrypt_api_key", "encrypt_api_key"]
