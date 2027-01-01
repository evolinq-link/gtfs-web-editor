"""リクエストのトランザクションは、応答を返す前にコミットする。

FastAPI の既定では yield 依存（`get_db`）の後処理が応答の送信後に走る。
そのままだと、ログイン直後の `/api/auth/me` がまだコミットされていないセッションを
探して 401 になり（CI の E2E で実際に起きた）、コミットに失敗しても利用者には
200 が返る。`app/api/deps.py` の `DbSession` は `scope="function"` にしてある。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import requires_db
from tests.factories import TEST_PASSWORD, make_user

pytestmark = requires_db


def test_commit_failure_is_reported_instead_of_success(
    db_client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_user(db_session, username="commit_before_response")
    db_session.commit()

    def failing_commit() -> None:
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(db_session, "commit", failing_commit)
    response = db_client.post(
        "/api/auth/login",
        json={"username": "commit_before_response", "password": TEST_PASSWORD},
    )

    # 応答後にコミットしていると、ここが 200（しかもセッション Cookie つき）になる
    assert response.status_code == 500, response.text
    assert "gtfs_session" not in response.cookies
