"""汎用の対称暗号化(Fernet)。

DB へ平文で置きたくない小さな秘密値（MFAシークレット、経路探索エンジンの
APIキー等）を、設定値から作った鍵で暗号化する。パスワードや復旧コードと
違い後で元の値が必要になる（ログイン時の TOTP 検証、外部 API への送信）
ため、一方向ハッシュ（`security/tokens.py`）ではなく可逆な暗号化を使う。

`security/totp.py` から抽出した（もとは MFA 専用だったが、経路探索の
APIキーにも同じ仕組みが要るようになったため共通化した）。
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet


def fernet_from(secret: str) -> Fernet:
    """任意の文字列から Fernet 鍵を作る。

    Fernet は32バイトの urlsafe-base64 形式の鍵を要求するが、設定値
    （`MFA_ENCRYPTION_KEY` 等）は任意の文字列でよいようにしたい。
    SHA-256 で32バイトへ丸めてから使うことで、設定値そのものを
    Fernet の鍵形式に強制しなくて済む。
    """
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


__all__ = ["fernet_from"]
