"""`feed_expiry_service` のテスト（feed_end_date のN日前からの警告メール）。

SES 送信は `test_password_reset.py` 等と同じ型で差し替える——ここでは
`get_ses_client` を fake に差し替え、実際のネットワーク接続は行わない。
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from app.models import Dataset, Project
from app.services import feed_expiry_service
from tests.conftest import requires_db
from tests.factories import make_project, make_project_member, make_user

pytestmark = requires_db


class _FakeSesClient:
    def __init__(self, *, fail_for: set[str] | None = None) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self._fail_for = fail_for or set()

    def send_email(self, *, to_address: str, subject: str, body_text: str) -> None:
        if to_address in self._fail_for:
            from app.integrations.email.ses_client import SesUnavailableError

            raise SesUnavailableError()
        self.sent.append((to_address, subject, body_text))


@pytest.fixture
def dataset(db_session: Session) -> Dataset:
    project = make_project(db_session, name="期限切れテスト")
    ds = Dataset(
        project_id=project.id,
        name="feed",
        source_type="upload",
        status="ready",
        feed_end_date=date.today() + timedelta(days=10),
    )
    db_session.add(ds)
    db_session.commit()
    return ds


# =============================================================================
# find_expiring_datasets
# =============================================================================
def test_find_expiring_datasets_includes_within_threshold_and_already_expired(
    db_session: Session,
) -> None:
    project = make_project(db_session, name="p")
    today = date.today()
    within = Dataset(
        project_id=project.id,
        name="within",
        source_type="upload",
        status="ready",
        feed_end_date=today + timedelta(days=5),
    )
    expired = Dataset(
        project_id=project.id,
        name="expired",
        source_type="upload",
        status="ready",
        feed_end_date=today - timedelta(days=3),
    )
    far_future = Dataset(
        project_id=project.id,
        name="far",
        source_type="upload",
        status="ready",
        feed_end_date=today + timedelta(days=90),
    )
    no_date = Dataset(project_id=project.id, name="no_date", source_type="upload", status="ready")
    db_session.add_all([within, expired, far_future, no_date])
    db_session.commit()

    result = feed_expiry_service.find_expiring_datasets(db_session, within_days=30, today=today)

    ids = {d.id for d in result}
    assert within.id in ids
    assert expired.id in ids
    assert far_future.id not in ids
    assert no_date.id not in ids


def test_find_expiring_datasets_excludes_archived_and_already_warned(
    db_session: Session,
) -> None:
    project = make_project(db_session, name="p")
    today = date.today()
    end = today + timedelta(days=5)
    archived = Dataset(
        project_id=project.id,
        name="archived",
        source_type="upload",
        status="archived",
        feed_end_date=end,
    )
    already_warned = Dataset(
        project_id=project.id,
        name="warned",
        source_type="upload",
        status="ready",
        feed_end_date=end,
        expiry_warning_sent_for_date=end,
    )
    re_expiring_after_reimport = Dataset(
        project_id=project.id,
        name="reimported",
        source_type="upload",
        status="ready",
        feed_end_date=end,
        expiry_warning_sent_for_date=end - timedelta(days=100),
    )
    db_session.add_all([archived, already_warned, re_expiring_after_reimport])
    db_session.commit()

    result = feed_expiry_service.find_expiring_datasets(db_session, within_days=30, today=today)

    ids = {d.id for d in result}
    assert archived.id not in ids
    assert already_warned.id not in ids
    assert re_expiring_after_reimport.id in ids


# =============================================================================
# _notification_recipients
# =============================================================================
def test_notification_recipients_excludes_non_member_admin_viewer_and_inactive(
    db_session: Session, dataset: Dataset
) -> None:
    project = db_session.get(Project, dataset.project_id)
    assert project is not None

    owner = make_user(db_session, username="owner1", is_system_admin=False)
    editor = make_user(db_session, username="editor1", is_system_admin=False)
    viewer = make_user(db_session, username="viewer1", is_system_admin=False)
    inactive_owner = make_user(
        db_session, username="inactive_owner", is_system_admin=False, is_active=False
    )
    make_project_member(db_session, project=project, user=owner, role="owner")
    make_project_member(db_session, project=project, user=editor, role="editor")
    make_project_member(db_session, project=project, user=viewer, role="viewer")
    make_project_member(db_session, project=project, user=inactive_owner, role="owner")

    outside_admin = make_user(
        db_session,
        username="sysadmin",
        is_system_admin=True,
        auto_enroll_projects=False,
    )
    db_session.commit()

    recipients = feed_expiry_service._notification_recipients(db_session, dataset)

    ids = {u.id for u in recipients}
    assert owner.id in ids
    assert editor.id in ids
    assert outside_admin.id not in ids
    assert viewer.id not in ids
    assert inactive_owner.id not in ids


# =============================================================================
# send_expiry_warnings
# =============================================================================
def test_send_expiry_warnings_sends_email_and_marks_dataset(
    db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = db_session.get(Project, dataset.project_id)
    assert project is not None
    owner = make_user(db_session, username="owner2", is_system_admin=False)
    make_project_member(db_session, project=project, user=owner, role="owner")
    db_session.commit()

    fake = _FakeSesClient()
    monkeypatch.setattr(feed_expiry_service, "get_ses_client", lambda: fake)

    sent = feed_expiry_service.send_expiry_warnings(db_session, within_days=30)

    assert sent == 1
    assert len(fake.sent) == 1
    to_address, subject, body = fake.sent[0]
    assert to_address == owner.email
    assert dataset.name in subject
    assert dataset.feed_end_date is not None
    assert dataset.feed_end_date.isoformat() in body

    db_session.refresh(dataset)
    assert dataset.expiry_warning_sent_for_date == dataset.feed_end_date


def test_send_expiry_warnings_is_idempotent_until_feed_end_date_changes(
    db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = db_session.get(Project, dataset.project_id)
    assert project is not None
    make_project_member(
        db_session,
        project=project,
        user=make_user(db_session, username="owner3", is_system_admin=False),
        role="owner",
    )
    db_session.commit()

    fake = _FakeSesClient()
    monkeypatch.setattr(feed_expiry_service, "get_ses_client", lambda: fake)

    first = feed_expiry_service.send_expiry_warnings(db_session, within_days=30)
    second = feed_expiry_service.send_expiry_warnings(db_session, within_days=30)
    assert first == 1
    assert second == 0
    assert len(fake.sent) == 1

    # 再取り込みで feed_end_date が変われば、新しい期限について改めて送る。
    dataset.feed_end_date = dataset.feed_end_date + timedelta(days=200)
    db_session.commit()
    third = feed_expiry_service.send_expiry_warnings(db_session, within_days=30)
    assert third == 0  # 200日後はwithin_days=30の対象外

    fourth = feed_expiry_service.send_expiry_warnings(db_session, within_days=400)
    assert fourth == 1
    assert len(fake.sent) == 2


def test_send_expiry_warnings_does_nothing_when_ses_not_configured(
    db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.integrations.email.ses_client import SesNotConfiguredError

    def _raise() -> None:
        raise SesNotConfiguredError()

    monkeypatch.setattr(feed_expiry_service, "get_ses_client", _raise)

    sent = feed_expiry_service.send_expiry_warnings(db_session, within_days=30)

    assert sent == 0
    db_session.refresh(dataset)
    assert dataset.expiry_warning_sent_for_date is None


def test_send_expiry_warnings_retries_next_run_on_ses_failure(
    db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = db_session.get(Project, dataset.project_id)
    assert project is not None
    owner = make_user(db_session, username="owner4", is_system_admin=False)
    make_project_member(db_session, project=project, user=owner, role="owner")
    db_session.commit()

    fake = _FakeSesClient(fail_for={owner.email})
    monkeypatch.setattr(feed_expiry_service, "get_ses_client", lambda: fake)

    sent = feed_expiry_service.send_expiry_warnings(db_session, within_days=30)

    assert sent == 0
    db_session.refresh(dataset)
    assert dataset.expiry_warning_sent_for_date is None

    # 次回、SESが復旧すれば送れる。
    fake._fail_for.clear()
    retried = feed_expiry_service.send_expiry_warnings(db_session, within_days=30)
    assert retried == 1
    assert len(fake.sent) == 1


def test_send_expiry_warnings_marks_dataset_with_no_recipients_to_avoid_daily_rechecks(
    db_session: Session, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeSesClient()
    monkeypatch.setattr(feed_expiry_service, "get_ses_client", lambda: fake)

    sent = feed_expiry_service.send_expiry_warnings(db_session, within_days=30)

    assert sent == 1
    assert fake.sent == []
    db_session.refresh(dataset)
    assert dataset.expiry_warning_sent_for_date == dataset.feed_end_date
