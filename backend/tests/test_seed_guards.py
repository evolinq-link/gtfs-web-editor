"""開発用 Seed の production 実行防止。"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.user import User
from app.seed import e2e, sample
from tests.conftest import requires_db
from tests.factories import make_user


def test_sample_refuses_production_without_touching_db(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sample, "get_settings", lambda: SimpleNamespace(is_production=True))

    def fail() -> None:
        raise AssertionError("production で DB に触れた")

    monkeypatch.setattr(sample, "session_scope", fail)

    assert sample.main() == 1
    assert "production" in capsys.readouterr().err


def test_e2e_refuses_production_without_touching_db(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(e2e, "get_settings", lambda: SimpleNamespace(is_production=True))

    def fail() -> None:
        raise AssertionError("production で DB に触れた")

    monkeypatch.setattr(e2e, "session_scope", fail)

    assert e2e.main() == 1
    assert "production" in capsys.readouterr().err


@requires_db
def test_sample_production_creates_no_users(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = db_session.scalar(select(func.count()).select_from(User))
    monkeypatch.setattr(sample, "get_settings", lambda: SimpleNamespace(is_production=True))

    assert sample.main() == 1
    assert db_session.scalar(select(func.count()).select_from(User)) == before


@requires_db
def test_sample_development_still_creates_users(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_user(db_session, username="admin", role="admin")
    db_session.commit()

    @contextlib.contextmanager
    def fake_session_scope() -> Iterator[Session]:
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    monkeypatch.setattr(sample, "session_scope", fake_session_scope)
    monkeypatch.setattr(sample, "get_settings", lambda: SimpleNamespace(is_production=False))

    assert sample.main() == 0
    usernames = set(db_session.scalars(select(User.username)).all())
    assert {"editor1", "viewer1"} <= usernames


@requires_db
def test_e2e_production_creates_no_users(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = db_session.scalar(select(func.count()).select_from(User))
    monkeypatch.setattr(e2e, "get_settings", lambda: SimpleNamespace(is_production=True))
    monkeypatch.setenv("E2E_PASSWORD", "e2e-test-password-1234")

    assert e2e.main() == 1
    assert db_session.scalar(select(func.count()).select_from(User)) == before


@requires_db
def test_e2e_development_still_creates_users(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    @contextlib.contextmanager
    def fake_session_scope() -> Iterator[Session]:
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    monkeypatch.setattr(e2e, "session_scope", fake_session_scope)
    monkeypatch.setattr(e2e, "get_settings", lambda: SimpleNamespace(is_production=False))
    monkeypatch.setenv("E2E_PASSWORD", "e2e-test-password-1234")
    monkeypatch.setattr(e2e, "_import_fixture", lambda: 0)
    monkeypatch.setattr(e2e, "_dataset_has_data", lambda name: True)

    assert e2e.main() == 0
    usernames = set(db_session.scalars(select(User.username)).all())
    assert {"e2e-owner", "e2e-editor", "e2e-viewer", "e2e-admin"} <= usernames
