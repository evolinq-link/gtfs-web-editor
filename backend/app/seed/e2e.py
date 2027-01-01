"""画面の結合テスト（Playwright）用の Seed。**開発と CI 専用。**

    docker compose exec -e E2E_PASSWORD=... backend python -m app.seed.e2e

権限ごとの画面の振る舞い（閲覧者には押せない・オーナーにだけ見える など）を
E2E で確かめるには、役割の違う利用者と、取り込み済みの Dataset が要る。
`app.seed.sample` の利用者はグローバルな権限しか持たず、Project に所属して
いないので使えない（一般の利用者の権限は Project 内の役割で決まる）。

作るもの（冪等。何度実行してもよい）:

- Project「E2E 事業者」（Basic プラン。プランで隠れる機能も試せるように）
- 利用者 `e2e-owner` / `e2e-editor` / `e2e-viewer`（グローバルな権限は閲覧者、
  システム管理者ではない）と、それぞれの Project 内の役割
- Dataset「E2E データ」（`tests/fixtures/gtfs/mini_feed_jp4` を取り込んだもの）
- システム管理者 `e2e-admin`（ユーザー管理などの管理者画面を確かめる。
  CI の初期 admin とは別にし、手元の開発 DB でも同じテストを流せるようにする）
"""

from __future__ import annotations

import os
import sys
import tempfile
import zipfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.logging import configure_logging
from app.models.dataset import Dataset
from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.user import User
from app.repositories import user_repository
from app.security.passwords import hash_password
from app.seed import import_gtfs

PROJECT_NAME = "E2E 事業者"
DATASET_NAME = "E2E データ"
FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "gtfs" / "mini_feed_jp4"

# (username, Project 内の役割)
MEMBERS = [
    ("e2e-owner", "owner"),
    ("e2e-editor", "editor"),
    ("e2e-viewer", "viewer"),
]


ADMIN_USERNAME = "e2e-admin"


def _ensure_user(session: Session, username: str, password: str, *, role: str = "viewer") -> User:
    user = user_repository.get_by_username(session, username)
    if user is None:
        user = user_repository.add(
            session,
            User(
                username=username,
                email=f"{username}@example.test",
                password_hash=hash_password(password),
                role=role,
                is_active=True,
                is_system_admin=role == "admin",
            ),
        )
        print(f"  作成: user {username}")
    return user


def _ensure_project(session: Session) -> Project:
    project = session.scalars(select(Project).where(Project.name == PROJECT_NAME)).first()
    if project is None:
        project = Project(name=PROJECT_NAME, plan="basic")
        session.add(project)
        session.flush()
        print(f"  作成: project {PROJECT_NAME}")
    return project


def _ensure_member(session: Session, project: Project, user: User, role: str) -> None:
    member = session.scalars(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
        )
    ).first()
    if member is None:
        session.add(ProjectMember(project_id=project.id, user_id=user.id, role=role))
    elif member.role != role:
        member.role = role
    session.flush()


def _dataset_has_data(project_name: str) -> bool:
    with session_scope() as session:
        dataset = session.scalars(
            select(Dataset)
            .join(Project, Project.id == Dataset.project_id)
            .where(Project.name == project_name, Dataset.name == DATASET_NAME)
        ).first()
        return dataset is not None and dataset.status in ("ready", "validation_error")


def _import_fixture() -> int:
    with tempfile.TemporaryDirectory() as workdir:
        zip_path = Path(workdir) / "e2e-feed.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(FIXTURE.iterdir()):
                if path.is_file():
                    archive.write(path, path.name)
        # `main` は実行記録のデコレータを通るため型が Any になる。終了コードとして扱う
        return int(
            import_gtfs.main([str(zip_path), "--project", PROJECT_NAME, "--dataset", DATASET_NAME])
        )


def main() -> int:
    if get_settings().is_production:
        print(
            "E2E 用 Seed は production では実行できません（APP_ENV=production）。",
            file=sys.stderr,
        )
        return 1

    configure_logging(level="INFO", fmt="console")
    password = os.environ.get("E2E_PASSWORD", "")
    if len(password) < 12:
        print("E2E_PASSWORD（12 文字以上）を環境変数で渡してください。", file=sys.stderr)
        return 1
    if not FIXTURE.is_dir():
        print(
            f"fixture がありません: {FIXTURE}（開発用のコンテナで実行してください）",
            file=sys.stderr,
        )
        return 1

    print("E2E 用の Seed を実行します。")
    with session_scope() as session:
        project = _ensure_project(session)
        for username, role in MEMBERS:
            _ensure_member(session, project, _ensure_user(session, username, password), role)
        _ensure_user(session, ADMIN_USERNAME, password, role="admin")

    if _dataset_has_data(PROJECT_NAME):
        print(f"  既存: dataset {DATASET_NAME}")
        return 0
    return _import_fixture()


if __name__ == "__main__":
    sys.exit(main())
