"""テスト用のデータ生成とログインヘルパー。"""

from __future__ import annotations

from dataclasses import dataclass

import pyotp
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.user import User
from app.security import totp
from app.security.passwords import hash_password

TEST_PASSWORD = "test-password-1234"

_PROJECT_ROLE_FOR = {"admin": "owner", "editor": "editor", "viewer": "viewer"}


def make_user(
    session: Session,
    *,
    username: str,
    role: str = "viewer",
    email: str | None = None,
    is_active: bool = True,
    password: str = TEST_PASSWORD,
    # **既定は True。** 複数事業者対応の前から存在するテストの大半は
    # Project への所属を一切セットアップしていないので、既定を False に
    # すると全滅する。所属スコープそのものを確かめるテストだけ明示的に
    # False を渡す（`tests/test_multi_tenant_isolation.py` 等）。
    is_system_admin: bool = True,
    # 既存 Project への自動メンバー登録を抑止する（権限制限のテスト用）。
    auto_enroll_projects: bool = True,
) -> User:
    user = User(
        username=username,
        email=email or f"{username}@example.test",
        password_hash=hash_password(password),
        role=role,
        is_active=is_active,
        is_system_admin=is_system_admin,
    )
    session.add(user)
    session.flush()
    if is_system_admin and auto_enroll_projects:
        project_role = _PROJECT_ROLE_FOR[role]
        for project in session.scalars(select(Project)).all():
            existing = session.scalar(
                select(ProjectMember.id).where(
                    ProjectMember.project_id == project.id,
                    ProjectMember.user_id == user.id,
                )
            )
            if existing is None:
                session.add(
                    ProjectMember(project_id=project.id, user_id=user.id, role=project_role)
                )
        session.flush()
    return user


def make_project(
    session: Session,
    *,
    name: str,
    owner: User | None = None,
    description: str | None = None,
    # **既定は basic。** 既存のテストの大半は料金プラン(free/basic)のことを
    # 一切知らないので、既定を free にすると時刻表・経路探索まわりのテストが
    # 全滅する。プランそのものを確かめるテストだけ明示的に "free" を渡す
    # （`make_user` の `is_system_admin: bool = True` と同じ理由）。
    plan: str = "basic",
) -> Project:
    project = Project(
        name=name,
        description=description,
        plan=plan,
        created_by=owner.id if owner else None,
        updated_by=owner.id if owner else None,
    )
    session.add(project)
    session.flush()
    for user in session.scalars(select(User).where(User.is_system_admin.is_(True))).all():
        existing = session.scalar(
            select(ProjectMember.id).where(
                ProjectMember.project_id == project.id,
                ProjectMember.user_id == user.id,
            )
        )
        if existing is None:
            session.add(
                ProjectMember(
                    project_id=project.id,
                    user_id=user.id,
                    role=_PROJECT_ROLE_FOR.get(user.role, "viewer"),
                )
            )
    session.flush()
    return project


def enable_mfa(session: Session, user: User, *, secret: str | None = None) -> str:
    """MFAを有効化する(テスト用に既知のシークレットを使えるようにする)。

    戻り値はシークレット(base32)。`pyotp.TOTP(secret).now()` でテストが
    「その瞬間の正しいコード」を計算できるようにするため、暗号化前の値を返す。
    """
    secret = secret or totp.generate_secret()
    user.mfa_enabled = True
    user.mfa_secret_encrypted = totp.encrypt_secret(secret)
    session.flush()
    return secret


def make_project_member(
    session: Session, *, project: Project, user: User, role: str
) -> ProjectMember:
    existing = session.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id,
            ProjectMember.user_id == user.id,
        )
    )
    if existing is not None:
        existing.role = role
        session.flush()
        return existing
    member = ProjectMember(project_id=project.id, user_id=user.id, role=role)
    session.add(member)
    session.flush()
    return member


@dataclass(slots=True)
class LoggedIn:
    """ログイン済みクライアントと利用者。"""

    client: TestClient
    user: User
    csrf_token: str


def login(client: TestClient, username: str, password: str = TEST_PASSWORD) -> str:
    """ログインして CSRF トークンをクライアントの既定ヘッダへ設定する。

    TestClient は Cookie を保持するため、以降のリクエストは認証済みになる。
    CSRF はヘッダにも同じ値が必要なので、ここで一度だけ設定する
    （毎テストで書くと必ず忘れる）。
    """
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text

    csrf_token = response.json()["csrf_token"]
    client.headers[get_settings().csrf_header_name] = csrf_token
    return csrf_token


def login_with_mfa(
    client: TestClient, username: str, secret: str, password: str = TEST_PASSWORD
) -> str:
    """MFAが有効なユーザー向けの2段階ログイン。`login` と同じく CSRF ヘッダを設定する。

    `secret` は `tests.factories.enable_mfa` が返した base32 シークレット。
    """
    first = client.post("/api/auth/login", json={"username": username, "password": password})
    assert first.status_code == 200, first.text
    challenge_token = first.json()["challenge_token"]

    second = client.post(
        "/api/auth/login/mfa",
        json={"challenge_token": challenge_token, "code": pyotp.TOTP(secret).now()},
    )
    assert second.status_code == 200, second.text

    csrf_token = second.json()["csrf_token"]
    client.headers[get_settings().csrf_header_name] = csrf_token
    return csrf_token


def login_as(
    client: TestClient, session: Session, *, username: str, role: str, is_system_admin: bool = True
) -> LoggedIn:
    """ユーザーを作ってログインするまでを一度に行う。"""
    user = make_user(session, username=username, role=role, is_system_admin=is_system_admin)
    session.commit()
    csrf_token = login(client, username)
    return LoggedIn(client=client, user=user, csrf_token=csrf_token)
