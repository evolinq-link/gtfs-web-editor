"""開発確認用の Seed（要件44）。

    docker compose exec backend python -m app.seed.sample

冪等に作る。既にあるものは作り直さない。開発中に何度も実行するため、
2 回目で失敗する Seed は使いものにならない。

M2 以降、Sample Dataset（tests/fixtures の最小 GTFS を取り込んだもの）も
ここへ追加する。
"""

from __future__ import annotations

import sys

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.logging import configure_logging, get_logger
from app.models.project import Project
from app.models.user import User
from app.repositories import project_repository, user_repository
from app.security.passwords import hash_password

logger = get_logger(__name__)

# 開発専用の固定パスワード。production では create_admin を使う。
DEV_PASSWORD = "devpassword1234"  # noqa: S105

SAMPLE_USERS = [
    ("editor1", "editor1@example.jp", "editor"),
    ("viewer1", "viewer1@example.jp", "viewer"),
]

SAMPLE_PROJECTS = [
    ("サンプル事業者A", "動作確認用の Project。GTFS-JP 第3版のデータを想定。"),
    ("サンプル事業者B", "動作確認用の Project（2 件目）。"),
]


def ensure_user(session: Session, username: str, email: str, role: str) -> User:
    existing = user_repository.get_by_username(session, username)
    if existing is not None:
        return existing

    user = user_repository.add(
        session,
        User(
            username=username,
            email=email,
            password_hash=hash_password(DEV_PASSWORD),
            role=role,
            is_active=True,
        ),
    )
    print(f"  作成: user {username} (role={role})")
    return user


def ensure_project(session: Session, name: str, description: str, owner: User) -> Project:
    existing = project_repository.get_by_name(session, name)
    if existing is not None:
        return existing

    project = project_repository.add(
        session,
        Project(
            name=name,
            description=description,
            created_by=owner.id,
            updated_by=owner.id,
        ),
    )
    print(f"  作成: project {name}")
    return project


def main() -> int:
    if get_settings().is_production:
        print(
            "開発用 Seed は production では実行できません（APP_ENV=production）。",
            file=sys.stderr,
        )
        return 1

    configure_logging(level="INFO", fmt="console")

    with session_scope() as session:
        admin = user_repository.get_by_username(session, "admin")
        if admin is None:
            print(
                "admin ユーザーがありません。先に次を実行してください:\n"
                "  python -m app.seed.create_admin --email admin@example.jp",
                file=sys.stderr,
            )
            return 1

        print("Seed を実行します。")
        for username, email, role in SAMPLE_USERS:
            ensure_user(session, username, email, role)

        for name, description in SAMPLE_PROJECTS:
            ensure_project(session, name, description, admin)

    print()
    print("完了しました。開発用ユーザーのパスワードは次のとおりです:")
    for username, _, role in SAMPLE_USERS:
        print(f"  {username} / {DEV_PASSWORD}  (role={role})")
    print()
    print("※ このパスワードは開発専用です。production では使わないでください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
