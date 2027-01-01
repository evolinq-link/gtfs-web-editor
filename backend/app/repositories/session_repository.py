"""user_sessions のクエリ。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.orm import Session, joinedload

from app.models.user import UserSession


def get_by_token_hash(session: Session, token_hash: str) -> UserSession | None:
    """トークンハッシュからセッションを引く。User も一緒に読む。

    認証は全リクエストで走るため、User を別クエリにすると 1 リクエストあたり
    2 クエリになる。joinedload で 1 回にする。
    """
    statement = (
        select(UserSession)
        .options(joinedload(UserSession.user))
        .where(UserSession.token_hash == token_hash)
    )
    return session.scalars(statement).unique().one_or_none()


def list_for_user(session: Session, user_id: int) -> list[UserSession]:
    statement = (
        select(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .order_by(UserSession.last_seen_at.desc())
    )
    return list(session.scalars(statement).all())


def add(session: Session, user_session: UserSession) -> UserSession:
    session.add(user_session)
    session.flush()
    return user_session


def revoke(session: Session, user_session: UserSession, now: datetime) -> None:
    user_session.revoked_at = now


def revoke_all_for_user(
    session: Session, user_id: int, now: datetime, *, except_session_id: str | None = None
) -> int:
    """ユーザーの全セッションを失効させる。

    パスワード変更時と管理者による強制ログアウトで使う。`except_session_id` を
    渡すと、その 1 つだけ残す（自分のパスワードを変えたときに自分だけ残る）。
    """
    statement = (
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if except_session_id is not None:
        statement = statement.where(UserSession.id != except_session_id)

    # session.execute は Result を返す型付けだが、UPDATE / DELETE では
    # 実体は CursorResult であり rowcount を持つ。
    result = cast("CursorResult[Any]", session.execute(statement))
    return result.rowcount


def touch(session: Session, user_session: UserSession, now: datetime, expires_at: datetime) -> None:
    """スライディング延長。`absolute_expires_at` は動かさない。"""
    user_session.last_seen_at = now
    user_session.expires_at = min(expires_at, user_session.absolute_expires_at)


def delete_expired(session: Session, now: datetime) -> int:
    """期限切れ・失効済みセッションを物理削除する。

    revoked_at を残しても監査価値はほぼ無い（audit_logs に LOGIN を記録する）。
    テーブルを小さく保つほうが認証クエリの性能に効く。
    """
    statement = delete(UserSession).where(
        (UserSession.absolute_expires_at < now)
        | (UserSession.expires_at < now)
        | (UserSession.revoked_at.is_not(None))
    )
    # session.execute は Result を返す型付けだが、UPDATE / DELETE では
    # 実体は CursorResult であり rowcount を持つ。
    result = cast("CursorResult[Any]", session.execute(statement))
    return result.rowcount
