"""初期 admin ユーザーを作成する（要件44 / 45）。

    docker compose exec backend python -m app.seed.create_admin \
        --username admin --email admin@example.jp

パスワードは対話入力を既定とし、`--password` でも渡せる。CI や自動化では
`GTFS_ADMIN_PASSWORD` 環境変数を使う。**コマンド履歴に残らない経路を用意する**
ことが目的である。
"""

from __future__ import annotations

import argparse
import getpass
import os
import secrets
import string
import sys
from datetime import UTC, datetime

from app.db import session_scope
from app.errors import AppError
from app.logging import configure_logging, get_logger
from app.repositories import session_repository, user_repository
from app.security.passwords import hash_password, validate_password_strength
from app.services import audit_service, mfa_service

logger = get_logger(__name__)

# 環境変数の「名前」であって秘密そのものではない
PASSWORD_ENV = "GTFS_ADMIN_PASSWORD"  # noqa: S105


def generate_password(length: int = 24) -> str:
    """記号を含む十分な長さのパスワード。

    紛らわしい文字（l / I / 1 / O / 0）を除く。管理者が手で転記する場面が
    あるため、読み違いを避ける。
    """
    alphabet = (
        "".join(c for c in string.ascii_letters if c not in "lIO")
        + "".join(c for c in string.digits if c not in "01")
        + "!@#$%^&*-_=+"
    )
    return "".join(secrets.choice(alphabet) for _ in range(length))


def resolve_password(cli_password: str | None, *, generate: bool) -> tuple[str, bool]:
    """パスワードを決める。戻り値は (パスワード, 自動生成したか)。"""
    if generate:
        return generate_password(), True

    if cli_password:
        return cli_password, False

    if env_password := os.environ.get(PASSWORD_ENV):
        return env_password, False

    if not sys.stdin.isatty():
        raise SystemExit(
            f"パスワードの指定がありません。--password、--generate-password、"
            f"または {PASSWORD_ENV} 環境変数を使ってください。"
        )

    first = getpass.getpass("パスワード: ")
    second = getpass.getpass("パスワード（確認）: ")
    if first != second:
        raise SystemExit("パスワードが一致しません。")
    return first, False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.seed.create_admin",
        description="初期 admin ユーザーを作成する",
    )
    parser.add_argument("--username", default="admin")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", default=None, help="非推奨: シェル履歴に残る")
    parser.add_argument(
        "--generate-password",
        action="store_true",
        help="安全なパスワードを生成して標準出力へ表示する",
    )
    parser.add_argument(
        "--promote-existing",
        action="store_true",
        help="同名ユーザーが既に居る場合、admin へ昇格して有効化する",
    )
    args = parser.parse_args(argv)

    configure_logging(level="INFO", fmt="console")

    password, generated = resolve_password(args.password, generate=args.generate_password)

    try:
        validate_password_strength(password)
    except AppError as exc:
        print(f"エラー: {exc.message}", file=sys.stderr)
        return 1

    with session_scope() as session:
        existing = user_repository.get_by_username(session, args.username)

        if existing is not None:
            if not args.promote_existing:
                print(
                    f"ユーザー '{args.username}' は既に存在します（role={existing.role}, "
                    f"active={existing.is_active}）。\n"
                    "昇格させる場合は --promote-existing を付けてください。",
                    file=sys.stderr,
                )
                return 1

            # role='admin' はシステム管理者でなければならない（CHECK 制約
            # system_admin_role_consistency / user_service と同じ片方向の強制）。
            existing.role = "admin"
            existing.is_system_admin = True
            existing.is_active = True
            existing.password_hash = hash_password(password)
            existing.failed_login_count = 0
            existing.locked_until = None
            session_repository.revoke_all_for_user(session, existing.id, datetime.now(UTC))
            mfa_service.revoke_all_trusted_devices(session, user_id=existing.id)
            user_id = existing.id
            action = "promoted"
        else:
            from app.models.user import User

            user = user_repository.add(
                session,
                User(
                    username=args.username,
                    email=args.email,
                    password_hash=hash_password(password),
                    role="admin",
                    is_system_admin=True,
                    is_active=True,
                ),
            )
            user_id = user.id
            action = "created"

        # コマンドからの操作なので操作者（user_id）は空になる
        audit_service.record(
            session,
            action="CREATE" if action == "created" else "UPDATE",
            entity_type="users",
            entity_id=user_id,
            summary=(
                f"create_admin コマンドで管理者「{args.username}」を"
                + ("作成" if action == "created" else "昇格し、パスワードを再設定")
            ),
        )

    print(f"admin ユーザーを{('作成' if action == 'created' else '更新')}しました。")
    print(f"  id       : {user_id}")
    print(f"  username : {args.username}")
    print(f"  email    : {args.email}")
    if generated:
        print()
        print("  パスワード（この場でしか表示されません。安全な場所へ保管してください）:")
        print(f"    {password}")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
