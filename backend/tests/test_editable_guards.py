"""編集可否（importing / archived / is_readonly）の統一ガードのテスト。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.gtfs.issues import IssueCollector
from app.gtfs.loader.importer import GtfsImporter
from app.integrations.archive import SafeZipArchive
from app.models import Dataset
from app.models.diff import DiffSet
from app.models.gtfs.core import Calendar, Service, Shape, ShapePoint, Stop, Trip
from app.models.gtfs.optional import FareAttribute, Translation
from app.services import import_service
from tests.conftest import requires_db
from tests.factories import login_as, make_project
from tests.gtfs_helpers import build_zip

pytestmark = requires_db


@pytest.fixture
def dataset(db_session: Session, tmp_path: Path) -> Dataset:
    project = make_project(db_session, name="編集ガード")
    db_session.add(project)
    db_session.flush()
    ds = Dataset(project_id=project.id, name="feed", source_type="upload", status="ready")
    db_session.add(ds)
    db_session.flush()

    zip_path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")
    with SafeZipArchive(zip_path) as archive:
        result = GtfsImporter(
            db_session,
            dataset_id=ds.id,
            archive=archive,
            collector=IssueCollector(),
            profile="gtfs_jp_4",
        ).run()
    import_service.apply_import_result(db_session, ds, result)
    db_session.commit()
    return ds


@pytest.fixture
def client(db_client: TestClient, db_session: Session) -> TestClient:
    login_as(db_client, db_session, username="editor_editable_guard", role="editor")
    return db_client


def _stop(db_session: Session, dataset: Dataset) -> Stop:
    return db_session.scalars(
        select(Stop).where(Stop.dataset_id == dataset.id, Stop.stop_id == "S1")
    ).one()


def _trip(db_session: Session, dataset: Dataset) -> Trip:
    return db_session.scalars(
        select(Trip).where(Trip.dataset_id == dataset.id, Trip.trip_id == "T1")
    ).one()


def _service(db_session: Session, dataset: Dataset) -> Service:
    return db_session.scalars(
        select(Service).where(Service.dataset_id == dataset.id).order_by(Service.pk)
    ).one()


def _shape(db_session: Session, dataset: Dataset) -> Shape:
    return db_session.scalars(select(Shape).where(Shape.dataset_id == dataset.id)).one()


def _calendar(db_session: Session, dataset: Dataset) -> Calendar:
    return db_session.scalars(
        select(Calendar).where(Calendar.dataset_id == dataset.id).order_by(Calendar.service_pk)
    ).one()


def _translation_count(db_session: Session, dataset: Dataset) -> int:
    return int(
        db_session.scalar(
            select(func.count())
            .select_from(Translation)
            .where(Translation.dataset_id == dataset.id)
        )
        or 0
    )


def _request_for(
    service: str, db_session: Session, dataset: Dataset
) -> tuple[str, str, dict[str, Any]]:
    if service == "gtfs_write":
        stop = _stop(db_session, dataset)
        return "PATCH", f"stops/{stop.pk}", {"version": stop.version, "stop_name": "変更後"}
    if service == "readings":
        stop = _stop(db_session, dataset)
        return (
            "PUT",
            "readings",
            {
                "table": "stops",
                "field": "stop_name",
                "record_pk": stop.pk,
                "text": "よみ",
            },
        )
    if service == "calendar":
        item = _service(db_session, dataset)
        return (
            "PUT",
            f"services/{item.pk}/calendar",
            {
                "version": item.version,
                "monday": 1,
                "tuesday": 1,
                "wednesday": 1,
                "thursday": 1,
                "friday": 1,
                "start_date": "20260101",
                "end_date": "20261231",
            },
        )
    if service == "fare":
        return "PUT", "fares/flat", {"price": 200}
    if service == "shape":
        shape = _shape(db_session, dataset)
        return (
            "POST",
            f"shapes/{shape.pk}/recalc-dist",
            {"version": shape.version, "dry_run": False},
        )
    if service == "trip":
        trip = _trip(db_session, dataset)
        return (
            "POST",
            f"trips/{trip.pk}/copy",
            {"version": trip.version, "new_trip_id": "COPY_GUARD"},
        )
    if service == "stops_excel":
        return "POST", "stops/table/apply", {"rows": [{"stop_name": "変更後"}]}
    if service == "diff":
        diff_set = db_session.scalars(
            select(DiffSet).where(DiffSet.source_dataset_id == dataset.id)
        ).one()
        return "POST", f"diff-sets/{diff_set.id}/apply", {}
    raise AssertionError(service)


def _snapshot(service: str, db_session: Session, dataset: Dataset) -> Any:
    if service == "gtfs_write":
        stop = _stop(db_session, dataset)
        return stop.stop_name, stop.version
    if service == "readings":
        return _translation_count(db_session, dataset)
    if service == "calendar":
        calendar = _calendar(db_session, dataset)
        return calendar.start_date, calendar.end_date
    if service == "fare":
        return int(
            db_session.scalar(
                select(func.count())
                .select_from(FareAttribute)
                .where(FareAttribute.dataset_id == dataset.id)
            )
            or 0
        )
    if service == "shape":
        shape = _shape(db_session, dataset)
        points = db_session.scalars(
            select(ShapePoint.shape_dist_traveled)
            .where(ShapePoint.shape_pk == shape.pk)
            .order_by(ShapePoint.shape_pt_sequence)
        ).all()
        return shape.version, list(points)
    if service == "trip":
        return int(
            db_session.scalar(
                select(func.count()).select_from(Trip).where(Trip.dataset_id == dataset.id)
            )
            or 0
        )
    if service == "stops_excel":
        return int(
            db_session.scalar(
                select(func.count()).select_from(Stop).where(Stop.dataset_id == dataset.id)
            )
            or 0
        )
    if service == "diff":
        diff_set = db_session.scalars(
            select(DiffSet).where(DiffSet.source_dataset_id == dataset.id)
        ).one()
        return diff_set.status
    raise AssertionError(service)


@pytest.mark.parametrize(
    "service",
    [
        "gtfs_write",
        "readings",
        "calendar",
        "fare",
        "shape",
        "trip",
        "stops_excel",
        "diff",
    ],
)
@pytest.mark.parametrize(
    ("state", "expected_code"),
    [
        ("importing", "DATASET_BUSY"),
        ("archived", "DATASET_ARCHIVED"),
        ("readonly", "DATASET_READONLY"),
    ],
)
def test_edit_endpoints_use_common_editable_guard(
    client: TestClient,
    db_session: Session,
    dataset: Dataset,
    service: str,
    state: str,
    expected_code: str,
) -> None:
    if state == "readonly":
        dataset.is_readonly = True
    else:
        dataset.status = state
    if service == "diff":
        db_session.add(
            DiffSet(
                name="ガード用差分",
                source_dataset_id=dataset.id,
                status="open",
                entry_count=0,
                format_version="1.0",
            )
        )
    db_session.commit()

    before = _snapshot(service, db_session, dataset)
    method, path, payload = _request_for(service, db_session, dataset)
    response = client.request(method, f"/api/datasets/{dataset.id}/{path}", json=payload)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == expected_code

    db_session.expire_all()
    assert _snapshot(service, db_session, dataset) == before


def test_readonly_can_be_cleared_via_dataset_update(
    client: TestClient, db_session: Session, dataset: Dataset
) -> None:
    dataset.is_readonly = True
    db_session.commit()

    response = client.patch(
        f"/api/datasets/{dataset.id}",
        json={"version": dataset.version, "is_readonly": False},
    )

    assert response.status_code == 200, response.text
    assert response.json()["is_readonly"] is False
