"""Validation エンドポイント（API 設計 5-4）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, status
from sqlalchemy import Select, select

from app.api.deps import CurrentAuth, DbSession, RequireDatasetAccess, RequireDatasetEditGtfs
from app.api.schemas.dataset import (
    EntityLink,
    JobAccepted,
    RunValidationRequest,
    ValidationIssueRead,
    ValidationRuleRead,
    ValidationRunDetail,
    ValidationRunRead,
)
from app.api.schemas.pagination import (
    PageParam,
    PageResponse,
    PageSizeParam,
    to_page_response,
)
from app.errors import NotFoundError
from app.gtfs.validation.runner import describe_rules
from app.models.validation import ValidationIssue, ValidationRun
from app.repositories.pagination import paginate
from app.services import job_service, validation_service

router = APIRouter(prefix="/api/datasets", tags=["validation"])

# entity_table → API リソースパス。
# UI はこれを画面ルートへ変換する（UI 設計 11-1）。
# stop_times / shape_points は単独の編集画面を持たないので親経由にする。
_RESOURCE_BY_TABLE = {
    "agency": "agency",
    "stops": "stops",
    "routes": "routes",
    "trips": "trips",
    "services": "services",
    "calendar": "services",
    "calendar_dates": "services",
    "shapes": "shapes",
    "shape_points": "shapes",
    "feed_info": "feed-info",
    "frequencies": "frequencies",
    "transfers": "transfers",
    "fare_attributes": "fare-attributes",
    "fare_rules": "fare-rules",
    "translations": "translations",
    "attributions": "attributions",
    "licenses": "licenses",
    "pathways": "pathways",
    "levels": "levels",
}


def _link_for(dataset_id: int, issue: ValidationIssue) -> EntityLink | None:
    """該当エンティティへの参照を作る（要件42）。

    `entity_pk` が無い指摘（ファイル欠落など）は遷移先が無いので None。
    """
    if issue.entity_pk is None or issue.entity_table is None:
        return None

    resource = _RESOURCE_BY_TABLE.get(issue.entity_table)
    if resource is None:
        return None

    # stop_times は Trip 経由。単独の編集画面を持たない（UI 設計 11-1）
    if issue.entity_table == "stop_times":
        return None

    return EntityLink(resource=f"/api/datasets/{dataset_id}/{resource}/{issue.entity_pk}")


@router.post(
    "/{dataset_id}/validation/runs",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Validation を実行",
)
def run_validation(
    payload: RunValidationRequest,
    dataset: RequireDatasetEditGtfs,
    auth: CurrentAuth,
    db: DbSession,
) -> JobAccepted:
    from app.errors import ConflictError

    if dataset.status == "importing":
        raise ConflictError(
            "取り込み中は検査を実行できません。完了してから実行してください。",
            code="DATASET_BUSY",
            details={"status": dataset.status},
        )
    job_service.ensure_no_running(db, job_types=("VALIDATE",), dataset_id=dataset.id)

    job = job_service.create(
        db,
        job_type="VALIDATE",
        dataset_id=dataset.id,
        project_id=dataset.project_id,
        params={"profile": payload.profile},
        actor=auth.user,
    )
    # Worker が Job 行を見つけられる保証をしてから積む(`datasets.py` の
    # EXPORT と同じ理由)。commit 前に delay() すると、手元より先に Worker が
    # 実行してしまい "job_not_found" で即終了 → Job が queued のまま残って
    # ensure_no_running を永久にブロックする事故が実際に起きた。
    db.commit()

    from app.jobs.tasks import validate_dataset

    job_service.enqueue_job(db, job, validate_dataset)

    return JobAccepted(job_id=job.id, type=job.type, status=job.status)


@router.get(
    "/{dataset_id}/validation/runs",
    response_model=PageResponse[ValidationRunRead],
    summary="Validation の実行履歴",
)
def list_runs(
    dataset: RequireDatasetAccess,
    db: DbSession,
    page: PageParam = 1,
    page_size: PageSizeParam = 20,
) -> PageResponse[ValidationRunRead]:
    statement: Select[tuple[ValidationRun]] = (
        select(ValidationRun)
        .where(ValidationRun.dataset_id == dataset.id)
        .order_by(ValidationRun.started_at.desc())
    )
    result = paginate(db, statement, page=page, page_size=page_size, count=True)
    return to_page_response(result, ValidationRunRead)


@router.get(
    "/{dataset_id}/validation/latest",
    response_model=ValidationRunDetail,
    summary="最新の Validation 結果",
)
def get_latest(dataset: RequireDatasetAccess, db: DbSession) -> ValidationRunDetail:
    run = validation_service.latest_run(db, dataset.id)
    if run is None:
        raise NotFoundError("Validation がまだ実行されていません。")

    return ValidationRunDetail(
        **ValidationRunRead.model_validate(run).model_dump(),
        by_code=validation_service.issue_summary_by_code(db, run.id),
    )


@router.get(
    "/{dataset_id}/validation/runs/{run_id}",
    response_model=ValidationRunDetail,
    summary="Validation の実行結果",
)
def get_run(dataset: RequireDatasetAccess, run_id: int, db: DbSession) -> ValidationRunDetail:
    run = validation_service.get_run(db, dataset.id, run_id)
    return ValidationRunDetail(
        **ValidationRunRead.model_validate(run).model_dump(),
        by_code=validation_service.issue_summary_by_code(db, run.id),
    )


@router.get(
    "/{dataset_id}/validation/runs/{run_id}/issues",
    response_model=PageResponse[ValidationIssueRead],
    summary="Validation の指摘一覧",
)
def list_issues(
    dataset: RequireDatasetAccess,
    run_id: int,
    db: DbSession,
    page: PageParam = 1,
    page_size: PageSizeParam = 100,
    severity: str | None = Query(default=None, description="ERROR / WARNING / INFO"),
    code: str | None = None,
    entity_table: str | None = None,
) -> PageResponse[ValidationIssueRead]:
    validation_service.get_run(db, dataset.id, run_id)

    statement: Select[tuple[ValidationIssue]] = select(ValidationIssue).where(
        ValidationIssue.run_id == run_id
    )
    if severity is not None:
        statement = statement.where(ValidationIssue.severity == severity.upper())
    if code is not None:
        statement = statement.where(ValidationIssue.code == code)
    if entity_table is not None:
        statement = statement.where(ValidationIssue.entity_table == entity_table)

    statement = statement.order_by(ValidationIssue.id)
    result = paginate(db, statement, page=page, page_size=page_size, count=True)

    response = to_page_response(result, ValidationIssueRead)
    # 該当エンティティへの参照を付ける（要件42）
    for item, issue in zip(response.items, result.items, strict=True):
        item.link = _link_for(dataset.id, issue)
    return response


@router.get(
    "/{dataset_id}/validation/rules",
    response_model=list[ValidationRuleRead],
    summary="適用されるルールの一覧",
    description=(
        "プロファイルが適用する全ルールの説明。"
        "GTFS-JP 移行のチェックリスト UI で意味を説明するために使う。"
    ),
)
def list_rules(
    dataset: RequireDatasetAccess,
    db: DbSession,
    profile: str | None = None,
) -> list[ValidationRuleRead]:
    resolved = profile or validation_service.resolve_profile(dataset)
    return [ValidationRuleRead(**entry) for entry in describe_rules(resolved)]
