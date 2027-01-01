"""独立した DB セッションでの同時編集（実 commit・別接続）のテスト。

SAVEPOINT のテストでは見えない「同じ version で同時に保存したら後勝ちで
上書きされる」問題を、実際に 2 つの接続を並走させて確認する。
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import select

from app.errors import ConflictError
from app.jobs import tasks
from app.models import Dataset, StopTime, Trip
from app.services import audit_service, trip_edit_service
from tests import test_job_concurrency as concurrency
from tests.conftest import requires_db

CommittedImport = concurrency.CommittedImport
committed_import = concurrency.committed_import

pytestmark = requires_db


def test_concurrent_stop_time_updates_with_same_version_do_not_overwrite(
    committed_import: CommittedImport,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = committed_import
    tasks.import_gtfs_zip(fixture.job_id)

    with fixture.sessions() as db:
        dataset = db.get(Dataset, fixture.dataset_id)
        assert dataset is not None
        trip = db.scalars(
            select(Trip).where(Trip.dataset_id == dataset.id, Trip.trip_id == "T1")
        ).one()
        trip_pk = trip.pk
        trip_version = trip.version
        stop_time = db.scalars(
            select(StopTime).where(StopTime.trip_pk == trip_pk).order_by(StopTime.stop_sequence)
        ).first()
        assert stop_time is not None
        stop_pk = stop_time.pk

    entered = threading.Event()
    release = threading.Event()
    original_record = audit_service.record
    first_call = {"claimed": False}

    def controlled_record(session: object, **kwargs: object) -> object:
        if not first_call["claimed"]:
            first_call["claimed"] = True
            entered.set()
            # トランザクション（Trip の行ロック）を保持したまま待つ
            assert release.wait(timeout=10)
        return original_record(session, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(audit_service, "record", controlled_record)

    first_result: dict[str, object] = {}
    second_result: dict[str, object] = {}

    def run(target: dict[str, object], new_time: str) -> None:
        with fixture.sessions.begin() as db:
            dataset = db.get(Dataset, fixture.dataset_id)
            assert dataset is not None
            try:
                result = trip_edit_service.update_stop_time(
                    db,
                    dataset,
                    trip_pk,
                    stop_pk,
                    version=trip_version,
                    arrival_time=new_time,
                    departure_time=new_time,
                    shift_following=False,
                )
                target["ok"] = result
            except Exception as exc:
                target["error"] = exc

    first = threading.Thread(target=run, args=(first_result, "07:01:00"))
    second = threading.Thread(target=run, args=(second_result, "07:02:00"))
    first.start()
    assert entered.wait(timeout=10), "最初の更新がロックを取得して監査に進まなかった"
    second.start()
    # 2 つ目が FOR UPDATE で待っていることを確認してから 1 つ目を終わらせる
    release.set()
    first.join(timeout=10)
    second.join(timeout=10)
    assert not first.is_alive() and not second.is_alive()

    succeeded = [result for result in (first_result, second_result) if "ok" in result]
    failed = [result for result in (first_result, second_result) if "error" in result]
    assert len(succeeded) == 1, (first_result, second_result)
    assert len(failed) == 1, (first_result, second_result)
    error = failed[0]["error"]
    assert isinstance(error, ConflictError)
    assert error.code == "VERSION_CONFLICT"

    success = succeeded[0]["ok"]
    assert isinstance(success, dict)
    winner_time = success["stop_time"]["arrival_time"]

    with fixture.sessions() as db:
        trip = db.get(Trip, trip_pk)
        assert trip is not None
        assert trip.version == trip_version + 1
        row = db.get(StopTime, stop_pk)
        assert row is not None
        assert row.arrival_time is not None
        from app.gtfs.gtfs_time import format_time

        assert format_time(row.arrival_time) == winner_time
