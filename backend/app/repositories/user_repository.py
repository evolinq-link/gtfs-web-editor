"""users のクエリ。

Repository はクエリだけを持ち、業務判断をしない（要件51-7）。commit も行わない
（トランザクション境界は `get_db` / `session_scope`）。
"""

from __future__ import annotations

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models.user import User
from app.repositories.pagination import Page, paginate


def get_by_id(session: Session, user_id: int) -> User | None:
    return session.get(User, user_id)


def get_by_username(session: Session, username: str) -> User | None:
    """大文字小文字を区別しない検索。

    UNIQUE インデックスも `lower(username)` なので、検索条件を揃えることで
    インデックスが使われる。
    """
    statement = select(User).where(func.lower(User.username) == username.lower())
    return session.scalars(statement).one_or_none()


def get_by_email(session: Session, email: str) -> User | None:
    statement = select(User).where(func.lower(User.email) == email.lower())
    return session.scalars(statement).one_or_none()


def get_by_username_or_email(session: Session, identifier: str) -> User | None:
    """ログイン識別子（ユーザー名 or メールアドレス）からユーザーを引く。

    ユーザー名を先に試し、無ければメールアドレスとして試す。1回の OR
    クエリにしないのは、ユーザー名は `.` `_` `@` `-` を許すため（`UsernameField`）
    「ある人のユーザー名が別の人のメールアドレスと一致する」ような衝突が
    理論上あり得て、OR 条件だと `MultipleResultsFound` になりうるため。
    ユーザー名一致を優先する動作を明確にする。
    """
    user = get_by_username(session, identifier)
    if user is not None:
        return user
    return get_by_email(session, identifier)


def list_users(
    session: Session,
    *,
    page: int,
    page_size: int,
    role: str | None = None,
    is_active: bool | None = None,
    keyword: str | None = None,
) -> Page[User]:
    statement: Select[tuple[User]] = select(User)

    if role is not None:
        statement = statement.where(User.role == role)
    if is_active is not None:
        statement = statement.where(User.is_active == is_active)
    if keyword:
        pattern = f"%{keyword}%"
        statement = statement.where(User.username.ilike(pattern) | User.email.ilike(pattern))

    statement = statement.order_by(User.username)

    # users は数十件規模なので COUNT を打ってよい
    return paginate(session, statement, page=page, page_size=page_size, count=True)


def count_active_admins(session: Session, *, exclude_user_id: int | None = None) -> int:
    """有効な admin の数。

    最後の admin を無効化・降格させない判定に使う（API 設計 3-2）。
    自分自身を除いた数を知りたいので `exclude_user_id` を受ける。
    """
    statement = (
        select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))
    )
    if exclude_user_id is not None:
        statement = statement.where(User.id != exclude_user_id)
    return session.scalar(statement) or 0


def add(session: Session, user: User) -> User:
    session.add(user)
    session.flush()
    return user
