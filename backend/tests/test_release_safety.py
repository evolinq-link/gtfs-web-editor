"""Fault injection for shipping fixes, with committed independent DB connections."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.gtfs.loader.importer import GtfsImporter
from app.integrations.storage import FileStore
from app.jobs import tasks
from app.models import Dataset, Job, Stop
from app.services import import_service, job_lease, job_service
from tests import test_job_concurrency as concurrency

CommittedImport = concurrency.CommittedImport
committed_import = concurrency.committed_import


@pytest.mark.parametrize("failure", ["delete", "statistics"])
def test_post_commit_failure_keeps_success(
    committed_import: CommittedImport, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("post-commit failure")

    if failure == "delete":
        monkeypatch.setattr(FileStore, "delete", fail)
    else:
        monkeypatch.setattr(import_service, "vacuum_analyze_after_import", fail)
    tasks.import_gtfs_zip(committed_import.job_id)
    with committed_import.sessions() as db:
        job = db.get(Job, committed_import.job_id)
        dataset = db.get(Dataset, committed_import.dataset_id)
        assert job is not None and job.status == "completed"
        assert dataset is not None and dataset.status != "import_failed"
        assert dataset.original_file_path
        assert FileStore().path_of(dataset.original_file_path).is_file()


def test_expired_worker_cannot_publish_and_recovery_retries(
    committed_import: CommittedImport, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = committed_import
    original = GtfsImporter._load_stops

    def lose_lease(importer: GtfsImporter) -> None:
        with fixture.sessions.begin() as db:
            job = db.get(Job, fixture.job_id)
            assert job is not None
            job.lease_expires_at = job_service._now() - timedelta(seconds=1)
            token = job.execution_token
        assert token is not None
        assert not job_lease.renew(fixture.job_id, token), "Expired owners cannot renew"
        job_lease.recover_expired()
        original(importer)

    monkeypatch.setattr(GtfsImporter, "_load_stops", lose_lease)
    tasks.import_gtfs_zip(fixture.job_id)
    job_lease.recover_expired()
    with fixture.sessions() as db:
        job = db.get(Job, fixture.job_id)
        dataset = db.get(Dataset, fixture.dataset_id)
        assert job is not None and job.status == "failed" and job.error_code == "WORKER_LOST"
        assert not job.recovery_pending
        assert dataset is not None and dataset.status == "import_failed"
        assert list(
            db.scalars(select(Stop.stop_id).where(Stop.dataset_id == fixture.dataset_id))
        ) == ["ORIGINAL"]
        assert fixture.original_path.is_file()


def test_heartbeat_retains_live_owner(committed_import: CommittedImport) -> None:
    fixture = committed_import
    with fixture.sessions.begin() as db:
        job = job_service.try_start(db, fixture.job_id)
        assert job is not None and job.execution_token is not None
        token = job.execution_token
        job.lease_expires_at = job_service._now() + timedelta(seconds=10)
    assert not job_lease.renew(fixture.job_id, "wrong-owner")
    assert job_lease.renew(fixture.job_id, token)
    job_lease.recover_expired()
    with fixture.sessions() as db:
        job = db.get(Job, fixture.job_id)
        assert job is not None and job.status == "running"
        assert job.lease_expires_at is not None
        assert job.lease_expires_at > job_service._now() + timedelta(seconds=60)


@pytest.mark.parametrize("kind", ["VALIDATE", "EXPORT"])
def test_running_cancel_rolls_back_results(
    committed_import: CommittedImport, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from app.gtfs.validation import runner
    from app.gtfs.writer import exporter
    from app.models.export import Export
    from app.models.user import User
    from app.models.validation import ValidationRun
    from tests.factories import make_user

    fixture = committed_import
    with fixture.sessions.begin() as db:
        actor = make_user(db, username=f"release-{fixture.job_id}", role="admin")
        actor_id = actor.id
        job = db.get(Job, fixture.job_id)
        dataset = db.get(Dataset, fixture.dataset_id)
        assert job is not None and dataset is not None
        job.type = kind
        job.created_by = actor_id
        job.params = {"skip_validation": True}
        dataset.status = "ready"

    calls: list[bool] = []

    def cancel(*args: object) -> None:
        with fixture.sessions.begin() as db:
            job = db.get(Job, fixture.job_id)
            assert job is not None
            calls.append(job_service.request_cancel(db, job))

    if kind == "VALIDATE":
        monkeypatch.setattr(runner, "rules_for", lambda _: (cancel,))
        task = tasks.validate_dataset
    else:
        original = exporter._write_csv

        def write(*args: object, **kwargs: object) -> int:
            if not calls:
                cancel()
            return original(*args, **kwargs)

        monkeypatch.setattr(exporter, "_write_csv", write)
        task = tasks.export_gtfs_zip
    try:
        task(fixture.job_id)
        assert calls and all(calls)
        with fixture.sessions() as db:
            job = db.get(Job, fixture.job_id)
            assert job is not None and job.status == "canceled"
            assert not list(
                db.scalars(select(Export.id).where(Export.dataset_id == fixture.dataset_id))
            )
            assert not list(
                db.scalars(
                    select(ValidationRun.id).where(ValidationRun.dataset_id == fixture.dataset_id)
                )
            )
        assert list(FileStore().root.rglob("*.zip")) == [fixture.original_path]
    finally:
        with fixture.sessions.begin() as db:
            actor = db.get(User, actor_id)
            if actor is not None:
                db.delete(actor)


@pytest.mark.parametrize("outcome", ["cancel", "failure", "success"])
def test_gis_partial_batches_are_hidden_until_success(
    committed_import: CommittedImport, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    from app.models.gis_layer import GisFeature, GisImportBatch, ProjectGisLayer
    from app.services import gis_import_service, gis_layer_service
    from tests.gis_helpers import shapefile_zip_bytes

    fixture = committed_import
    source = fixture.incoming_path
    source.write_bytes(shapefile_zip_bytes(geometry_kind="point"))
    with fixture.sessions.begin() as db:
        batch = GisImportBatch(
            layer_type="school", prefecture_code="13", source_filename="school.zip"
        )
        db.add(batch)
        db.flush()
        batch_id = batch.id
        job = db.get(Job, fixture.job_id)
        assert job is not None
        job.type = "IMPORT_GIS_LAYER"
        job.params = {"batch_id": batch_id, "temp_path": str(source), "source": "upload"}
        db.add(
            ProjectGisLayer(
                project_id=fixture.project_id,
                layer_type="school",
                enabled=True,
                prefecture_codes=["13"],
            )
        )
    monkeypatch.setattr(gis_import_service, "BATCH_INSERT_SIZE", 1)
    original = job_service.report_progress
    observations: list[bool] = []

    def observe(job_id: int, *, step: str, percent: int, **kwargs: object) -> None:
        original(job_id, step=step, percent=percent, **kwargs)
        if step != "取り込み中" or percent <= 40:
            return
        with fixture.sessions.begin() as db:
            dataset = db.get(Dataset, fixture.dataset_id)
            assert dataset is not None
            assert list(
                db.scalars(select(GisFeature.id).where(GisFeature.import_batch_id == batch_id))
            )
            assert not gis_layer_service.layer_features_geojson(db, dataset, "school").features
            observations.append(True)
            if outcome == "cancel":
                job = db.get(Job, job_id)
                assert job is not None
                job_service.request_cancel(db, job)
        if outcome == "failure":
            raise OSError("failed after a committed GIS chunk")

    monkeypatch.setattr(job_service, "report_progress", observe)
    try:
        tasks.import_gis_layer(fixture.job_id)
        assert observations
        with fixture.sessions() as db:
            job = db.get(Job, fixture.job_id)
            dataset = db.get(Dataset, fixture.dataset_id)
            assert job is not None and dataset is not None
            assert (
                job.status
                == {"cancel": "canceled", "failure": "failed", "success": "completed"}[outcome]
            )
            features = gis_layer_service.layer_features_geojson(db, dataset, "school").features
            assert bool(features) == (outcome == "success")
            if outcome != "success":
                assert not list(
                    db.scalars(select(GisFeature.id).where(GisFeature.import_batch_id == batch_id))
                )
    finally:
        with fixture.sessions.begin() as db:
            batch = db.get(GisImportBatch, batch_id)
            if batch is not None:
                db.delete(batch)


def test_gc_preserves_referenced_original(committed_import: CommittedImport) -> None:
    import os

    from app.ops.cleanup_files import collect
    from app.ops.maintenance import backup_lock

    fixture = committed_import
    orphan = fixture.original_path.parent / "orphan.zip"
    orphan.write_bytes(b"orphan")
    os.utime(orphan, (0, 0))
    os.utime(fixture.original_path, (0, 0))
    with backup_lock(), fixture.sessions() as db:
        paths = collect(db, FileStore().root, apply=False)
        assert orphan.relative_to(FileStore().root).as_posix() in paths
        assert orphan.exists()
        collect(db, FileStore().root, apply=True)
    assert not orphan.exists()
    assert fixture.original_path.exists()


def test_killed_process_is_recovered(committed_import: CommittedImport) -> None:
    import select as io_select
    import subprocess
    import sys

    fixture = committed_import
    script = """
import sys, time
from app.db import session_scope
from app.services import job_service
from app.services.job_lease import execution
@execution
def run():
    with session_scope() as db:
        assert job_service.try_start(db, int(sys.argv[1])) is not None
        db.commit()
        print('STARTED', flush=True)
        time.sleep(300)
run()
"""
    process = subprocess.Popen(  # noqa: S603 - fixed test program, test DB inherited from fixture
        [sys.executable, "-c", script, str(fixture.job_id)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert process.stdout is not None
        ready, _, _ = io_select.select([process.stdout], [], [], 60)
        assert ready, "Worker test process did not start"
        assert process.stdout.readline().strip() == b"STARTED"
        process.kill()
        process.wait(timeout=10)
        job_lease.recover_expired()
        with fixture.sessions.begin() as db:
            job = db.get(Job, fixture.job_id)
            assert job is not None and job.status == "running", "Do not reap before the deadline"
            job.lease_expires_at = job_service._now() - timedelta(seconds=1)
        job_lease.recover_expired()
        with fixture.sessions() as db:
            job = db.get(Job, fixture.job_id)
            dataset = db.get(Dataset, fixture.dataset_id)
            assert job is not None and job.error_code == "WORKER_LOST"
            assert dataset is not None and dataset.status == "import_failed"
            assert fixture.original_path.exists()
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)


@pytest.mark.parametrize("lock_row", [False, True])
def test_gis_recovery_commits_state_before_chunk_cleanup(
    committed_import: CommittedImport, monkeypatch: pytest.MonkeyPatch, lock_row: bool
) -> None:
    from sqlalchemy import event

    from app.models.gis_layer import GisFeature, GisImportBatch

    fixture = committed_import
    monkeypatch.setattr(job_lease, "GIS_RECOVERY_CHUNK_SIZE", 2)
    with fixture.sessions.begin() as db:
        engine = db.get_bind()
        batch = GisImportBatch(
            layer_type="school", prefecture_code="13", source_filename="lost.zip"
        )
        other = GisImportBatch(
            layer_type="school",
            prefecture_code="13",
            source_filename="keep.zip",
            status="completed",
        )
        db.add_all([batch, other])
        db.flush()
        batch_id, other_id = batch.id, other.id
        for owner in (batch_id, batch_id, batch_id, other_id):
            db.add(
                GisFeature(
                    layer_type="school",
                    prefecture_code="13",
                    import_batch_id=owner,
                    geom="SRID=4326;POINT(139 35)",
                    properties={},
                )
            )
        job = db.get(Job, fixture.job_id)
        assert job is not None
        job.type = "IMPORT_GIS_LAYER"
        job.params = {"batch_id": batch_id}
        job.status = "running"
        job.lease_expires_at = job_service._now() - timedelta(seconds=1)

    def timeout_delete(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("DELETE FROM gis_features"):
            # Real PostgreSQL statement timeout; the state-release commit must survive it.
            cursor.execute("SELECT pg_sleep(3)")

    def remaining() -> list[int]:
        with fixture.sessions() as db:
            job = db.get(Job, fixture.job_id)
            batch = db.get(GisImportBatch, batch_id)
            assert job is not None and job.status == "failed"
            assert batch is not None and batch.status == "failed"
            rows = list(
                db.scalars(select(GisFeature.id).where(GisFeature.import_batch_id == batch_id))
            )
            assert job.recovery_pending == bool(rows)
            assert (
                len(
                    list(
                        db.scalars(
                            select(GisFeature.id).where(GisFeature.import_batch_id == other_id)
                        )
                    )
                )
                == 1
            )
            return rows

    try:
        event.listen(engine, "before_cursor_execute", timeout_delete)
        try:
            job_lease.recover_expired()
        finally:
            event.remove(engine, "before_cursor_execute", timeout_delete)
        rows = remaining()
        assert len(rows) == 3
        with fixture.sessions() as locker:
            if lock_row:
                locker.execute(
                    select(GisFeature.id).where(GisFeature.id == rows[0]).with_for_update()
                )
            job_lease.recover_expired()
            assert len(remaining()) == 1, "Only one two-row chunk per sweep"
            job_lease.recover_expired()
            assert len(remaining()) == (1 if lock_row else 0)
            locker.rollback()
        job_lease.recover_expired()
        assert remaining() == []
        job_lease.recover_expired()
        assert remaining() == []
    finally:
        with fixture.sessions.begin() as db:
            for batch_id_to_delete in (batch_id, other_id):
                item = db.get(GisImportBatch, batch_id_to_delete)
                if item is not None:
                    db.delete(item)
