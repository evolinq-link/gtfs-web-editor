"""GTFS フィードの有効期限切れ警告（feed_end_date のN日前からメール通知）。

`app/scheduler/main.py`（rt-scheduler）から1日1回呼ばれる。Celery Beat を
新設しないのは、このプロセスが既に定期的にDBを見る役割を持っており
（M9のRTポーリング投入用、現状はheartbeatのみ）、1日1回の軽い追加チェックを
間借りする方が構成要素を増やさずに済むため。

送信先は Project の owner/editor（`Permission.IMPORT` を持つ役割）と
システム管理者。再取り込みを実際に行える人にだけ届ける。
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.integrations.email import get_ses_client
from app.integrations.email.ses_client import SesNotConfiguredError, SesUnavailableError
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.project import Project
from app.models.project_member import ProjectMember
from app.models.user import User

logger = get_logger(__name__)

# 取り込み直後・取り込み中・archived は「今すぐ再取り込みを促す」対象ではない。
_EXCLUDED_STATUSES = ("archived", "created", "importing")

# 再取り込みを実際に行える project_members.role（owner→admin / editor→editor、
# いずれも Permission.IMPORT を持つ。詳細は app/security/project_scope.py）。
_NOTIFIABLE_PROJECT_ROLES = ("owner", "editor")


def find_expiring_datasets(
    session: Session, *, within_days: int, today: date | None = None
) -> list[Dataset]:
    """`today` から `within_days` 日以内（経過後も含む）に feed_end_date を
    迎える、未警告の Dataset を返す。

    既に期限を過ぎていても対象に含める。再取り込みの緊急度が上がりこそすれ、
    警告を止める理由が無いため。
    """
    today = today or date.today()
    threshold = today + timedelta(days=within_days)
    statement = select(Dataset).where(
        Dataset.feed_end_date.is_not(None),
        Dataset.feed_end_date <= threshold,
        Dataset.status.not_in(_EXCLUDED_STATUSES),
        (Dataset.expiry_warning_sent_for_date.is_(None))
        | (Dataset.expiry_warning_sent_for_date != Dataset.feed_end_date),
    )
    return list(session.scalars(statement))


def _notification_recipients(session: Session, dataset: Dataset) -> list[User]:
    """この Dataset を再取り込みできる、通知対象のユーザー。"""
    member_ids = select(ProjectMember.user_id).where(
        ProjectMember.project_id == dataset.project_id,
        ProjectMember.role.in_(_NOTIFIABLE_PROJECT_ROLES),
    )
    statement = select(User).where(
        User.is_active.is_(True),
        User.id.in_(member_ids) | User.is_system_admin.is_(True),
    )
    return list(session.scalars(statement))


def _build_warning_email(dataset: Dataset, project: Project, *, today: date) -> tuple[str, str]:
    settings = get_settings()
    assert dataset.feed_end_date is not None  # find_expiring_datasets が保証する
    days_left = (dataset.feed_end_date - today).days
    if days_left < 0:
        urgency = f"{-days_left}日前に有効期限が切れています。"
    elif days_left == 0:
        urgency = "本日が有効期限です。"
    else:
        urgency = f"有効期限まで残り{days_left}日です。"

    subject = f"【{settings.app_name}】「{dataset.name}」の有効期限が近づいています"
    url = f"{settings.public_base_url.rstrip('/')}/datasets/{dataset.id}"
    body = (
        f"{project.name} / {dataset.name} の GTFS フィードについてお知らせです。\n\n"
        f"有効期限（feed_end_date）: {dataset.feed_end_date.isoformat()}\n"
        f"{urgency}\n\n"
        "新しい版を取り込むか、feed_info.txt / calendar.txt の有効期間を"
        "更新してください。\n\n"
        f"{url}\n"
    )
    return subject, body


def send_expiry_warnings(session: Session, *, within_days: int | None = None) -> int:
    """対象 Dataset ぶん、通知先ユーザーへ期限切れ警告メールを送る。

    `within_days` を省略すると設定値（既定30日）を使う。戻り値は「警告済みに
    確定した」Dataset 件数。宛先が1件も居ない Dataset も、再チェックし続ける
    意味が薄いため警告済みに数える。SES 側の一時的な失敗（`SesUnavailableError`）
    は確定させず、次回チェックで再送を試みる。
    """
    settings = get_settings()
    threshold_days = within_days if within_days is not None else settings.feed_expiry_warning_days
    today = date.today()

    try:
        client = get_ses_client()
    except SesNotConfiguredError:
        # 未構成の環境では何もしない（SES 全般の既定方針と同じ）。
        return 0

    confirmed = 0
    for dataset in find_expiring_datasets(session, within_days=threshold_days, today=today):
        assert dataset.feed_end_date is not None  # find_expiring_datasets が保証する
        feed_end_date = dataset.feed_end_date

        project = session.get(Project, dataset.project_id)
        if project is None:
            continue

        recipients = _notification_recipients(session, dataset)
        if not recipients:
            logger.warning(
                "feed expiry warning: no notifiable recipients",
                extra={"extra_fields": {"dataset_id": dataset.id, "project_id": project.id}},
            )
            dataset.expiry_warning_sent_for_date = dataset.feed_end_date
            confirmed += 1
            continue

        subject, body = _build_warning_email(dataset, project, today=today)
        any_sent = False
        for user in recipients:
            try:
                client.send_email(to_address=user.email, subject=subject, body_text=body)
                any_sent = True
            except SesUnavailableError:
                logger.warning(
                    "feed expiry warning email failed",
                    extra={"extra_fields": {"dataset_id": dataset.id, "user_id": user.id}},
                )

        if any_sent:
            dataset.expiry_warning_sent_for_date = dataset.feed_end_date
            confirmed += 1
            logger.info(
                "feed expiry warning sent",
                extra={
                    "extra_fields": {
                        "dataset_id": dataset.id,
                        "feed_end_date": feed_end_date.isoformat(),
                        "recipients": len(recipients),
                    }
                },
            )

    if confirmed:
        session.commit()
    return confirmed
