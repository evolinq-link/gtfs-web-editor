"""projects のクエリ。"""

from __future__ import annotations

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.user import User
from app.repositories.pagination import Page, paginate


def get_by_id(session: Session, project_id: int) -> Project | None:
    return session.get(Project, project_id)


def get_by_name(session: Session, name: str) -> Project | None:
    statement = select(Project).where(func.lower(Project.name) == name.lower())
    return session.scalars(statement).one_or_none()


def list_projects(
    session: Session,
    *,
    user: User,
    page: int,
    page_size: int,
    keyword: str | None = None,
    sort: str = "name",
) -> Page[Project]:
    statement: Select[tuple[Project]] = select(Project)

    # **複数事業者対応。** システム管理者以外は、所属する Project だけに絞る
    # （SQL の段階で絞り、行ごとの Python チェックにしない）。
    if not user.is_system_admin:
        statement = statement.where(
            Project.id.in_(select(ProjectMember.project_id).where(ProjectMember.user_id == user.id))
        )

    if keyword:
        pattern = f"%{keyword}%"
        statement = statement.where(
            Project.name.ilike(pattern) | Project.description.ilike(pattern)
        )

    # 許可列のホワイトリスト（API 設計 1-6）。ここに無い列は Service が弾く。
    sort_columns = {
        "name": Project.name,
        "created_at": Project.created_at,
        "updated_at": Project.updated_at,
    }
    descending = sort.startswith("-")
    column = sort_columns[sort.lstrip("-")]
    statement = statement.order_by(column.desc() if descending else column.asc())

    return paginate(session, statement, page=page, page_size=page_size, count=True)


SORTABLE_COLUMNS = frozenset({"name", "created_at", "updated_at"})


def add(session: Session, project: Project) -> Project:
    session.add(project)
    session.flush()
    return project


def delete(session: Session, project: Project) -> None:
    session.delete(project)


def count_datasets(session: Session, project_id: int) -> int:
    """配下の Dataset 件数。

    Project 削除の可否判定に使う（API 設計 4章: Dataset が 1 件でもあれば 409）。
    datasets テーブルは M2 で追加されるため、それまでは 0 を返す。

    テーブルの存在確認を毎回するのは無駄なので、M2 で datasets モデルを
    import した実装に置き換える。
    """
    from sqlalchemy import inspect, text

    inspector = inspect(session.get_bind())
    if not inspector.has_table("datasets"):
        return 0

    result = session.execute(
        text("SELECT count(*) FROM datasets WHERE project_id = :pid"),
        {"pid": project_id},
    )
    return int(result.scalar() or 0)
