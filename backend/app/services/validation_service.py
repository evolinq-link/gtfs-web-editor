"""Validation の実行と保存（設計書 E-5 / API 設計 5-4）。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, literal, select
from sqlalchemy.orm import Session

from app.errors import NotFoundError
from app.gtfs.csv_reader import FileMeta
from app.gtfs.issues import IssueCollector
from app.gtfs.spec import GtfsSpec, get_spec, profile_for_version
from app.gtfs.tables import get_table
from app.gtfs.validation.context import ValidationContext
from app.gtfs.validation.runner import VALIDATOR_VERSION, run_validation
from app.logging import get_logger
from app.models.dataset import Dataset, DatasetFile
from app.models.user import User
from app.models.validation import ValidationIssue, ValidationRun
from app.services import job_service

logger = get_logger(__name__)

# 1 回の INSERT でまとめる指摘の数
_ISSUE_BATCH = 1_000


def resolve_profile(dataset: Dataset) -> str:
    """この Dataset に適用するプロファイル（設計書 A-5-6）。

    **Dataset 単位の設定が主**であり、無ければ取り込み元の版から導く。
    グローバル設定は新規 Import 時の初期値にすぎない。
    """
    if dataset.validation_profile:
        return dataset.validation_profile
    return profile_for_version(dataset.gtfs_jp_version)


def build_context(
    session: Session,
    dataset: Dataset,
    *,
    profile: str | None = None,
    collector: IssueCollector | None = None,
    file_metas: dict[str, FileMeta] | None = None,
    present_files: frozenset[str] | None = None,
    row_counts: dict[str, int] | None = None,
) -> ValidationContext:
    """Validation の文脈を組み立てる。

    Import 直後は Importer が持つメタ情報を使う。再検証では
    `dataset_files` と `row_counts` から復元する（原本 ZIP を読み直さない）。
    """
    resolved_profile = profile or resolve_profile(dataset)
    spec = get_spec(resolved_profile)

    if present_files is None or file_metas is None:
        files = session.scalars(
            select(DatasetFile).where(
                DatasetFile.dataset_id == dataset.id, DatasetFile.present.is_(True)
            )
        ).all()
        ledger_present = frozenset(item.filename for item in files)
        ledger_metas = {
            item.filename: FileMeta(
                filename=item.filename,
                encoding=item.encoding or "utf-8",
                newline=item.newline or "CRLF",
                header_columns=list(item.header_columns),
                unknown_columns=list(item.unknown_columns),
                row_count=item.row_count or 0,
                byte_size=item.byte_size or 0,
            )
            for item in files
        }
        db_files = _files_with_rows(session, dataset.id, resolved_profile)
        candidates = ledger_present | db_files
    else:
        ledger_present = frozenset(present_files)
        ledger_metas = dict(file_metas)
        db_files = _files_with_rows(session, dataset.id, resolved_profile)
        candidates = ledger_present

    # **Export が書かないファイルを「存在する」と扱わない。**
    #
    # 出力は 0 行のテーブルをファイルごと除く（`writer/exporter.py`）。
    # 台帳だけを見ると、取り込み時にヘッダだけだった `transfers.txt` が
    # 残り、ZIP には無いのに「データ行がありません (EMPTY_FILE)」と指摘され
    # 続ける。Export と同じ判断（行が無ければファイルも無い）に揃える。
    omitted = _files_exported_empty(spec, db_files, candidates)
    present_files = frozenset(name for name in candidates if name not in omitted)
    file_metas = {name: meta for name, meta in ledger_metas.items() if name not in omitted}

    return ValidationContext(
        session=session,
        dataset_id=dataset.id,
        spec=spec,
        collector=collector or IssueCollector(),
        present_files=present_files,
        file_metas=file_metas,
        row_counts=row_counts if row_counts is not None else dict(dataset.row_counts),
        gtfs_jp_version=dataset.gtfs_jp_version,
        fare_attributes_exempt=dataset.fare_attributes_exempt,
    )


def _files_exported_empty(
    spec: GtfsSpec,
    files_with_rows: frozenset[str],
    candidates: frozenset[str],
) -> set[str]:
    """表に 1 行も無いため Export が ZIP に含めないファイル名。

    テーブルを持たないファイル（未認識の Tier D など）はそのまま残す。
    """
    omitted: set[str] = set()
    for file_spec in spec.files:
        if file_spec.filename not in candidates:
            continue
        if file_spec.filename in files_with_rows:
            continue
        if file_spec.table is None:
            continue
        info = get_table(file_spec.table)
        if info is None or info.virtual_spec is file_spec:
            continue
        omitted.add(file_spec.filename)
    return omitted


def _files_with_rows(session: Session, dataset_id: int, profile: str) -> frozenset[str]:
    """行があるテーブルに対応するファイル名。

    `COUNT(*)` ではなく `EXISTS` を使う。`stop_times` は数百万行になりうるので、
    「1 行でもあるか」を数え上げで確かめてはいけない（要件36）。
    `dataset_id` を持たない表（`stop_times` / `shape_points` / 設計書 D-10）は
    親を辿る。
    """
    found: set[str] = set()
    for file_spec in get_spec(profile).files:
        if file_spec.table is None:
            continue
        info = get_table(file_spec.table)
        if info is None or info.virtual_spec is file_spec:
            continue

        model = info.model
        if hasattr(model, "dataset_id"):
            condition = model.dataset_id == dataset_id
            statement = select(literal(1)).where(condition).limit(1)
        elif info.parent_attr and info.parent_table:
            parent = get_table(info.parent_table)
            if parent is None:
                continue
            statement = (
                select(literal(1))
                .select_from(model)
                .join(parent.model, parent.model.pk == getattr(model, info.parent_attr))
                .where(parent.model.dataset_id == dataset_id)
                .limit(1)
            )
        else:
            continue

        if session.scalar(statement) is not None:
            found.add(file_spec.filename)
    return frozenset(found)


def persist_run(
    session: Session,
    dataset: Dataset,
    ctx: ValidationContext,
    *,
    trigger: str,
    started_at: datetime,
    job_id: int | None = None,
    actor: User | None = None,
) -> ValidationRun:
    """実行結果を保存し、Dataset の状態を更新する。"""
    collector = ctx.collector

    # 取り込み中に別リクエストの検証が Dataset の状態を上書きしないよう、
    # Dataset 行をロックして現在の状態を確認してから確定する。
    locked_status = session.scalar(
        select(Dataset.status).where(Dataset.id == dataset.id).with_for_update()
    )
    if locked_status == "importing" and trigger != "import":
        from app.errors import ConflictError

        raise ConflictError(
            "取り込み中は検査を実行できません。",
            code="DATASET_BUSY",
            details={"status": locked_status},
        )

    run = ValidationRun(
        dataset_id=dataset.id,
        trigger=trigger,
        profile=ctx.spec.profile,
        validator_version=VALIDATOR_VERSION,
        external_validator=None,
        job_id=job_id,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        error_count=collector.error_count,
        warning_count=collector.warning_count,
        info_count=collector.info_count,
        truncated_codes=[
            {"code": item.code, "stored": item.stored, "total": item.total}
            for item in collector.truncated()
        ],
        created_by=actor.id if actor else None,
    )
    session.add(run)
    session.flush()

    batch: list[ValidationIssue] = []
    for issue in collector.issues:
        batch.append(
            ValidationIssue(
                run_id=run.id,
                dataset_id=dataset.id,
                severity=issue.severity.value,
                code=issue.code,
                message=issue.message,
                entity_table=issue.entity_table,
                entity_pk=issue.entity_pk,
                entity_gtfs_id=issue.entity_gtfs_id,
                filename=issue.filename,
                line_number=issue.line_number,
                column_name=issue.column_name,
                context=issue.context,
            )
        )
        if len(batch) >= _ISSUE_BATCH:
            session.add_all(batch)
            session.flush()
            batch = []

    if batch:
        session.add_all(batch)
        session.flush()

    if trigger == "pre_export" and ctx.spec.profile != resolve_profile(dataset):
        return run

    dataset.latest_validation_run_id = run.id
    # ERROR があっても閲覧できる状態にする（要件12）。
    # 編集も許す（参照が壊れた行を直せる方が実用的 / 設計書 Q4）。
    dataset.status = "validation_error" if collector.has_errors() else "ready"
    session.flush()

    logger.info(
        "validation finished",
        extra={
            "extra_fields": {
                "dataset_id": dataset.id,
                "profile": ctx.spec.profile,
                "errors": run.error_count,
                "warnings": run.warning_count,
                "infos": run.info_count,
            }
        },
    )
    return run


def validate_dataset(
    session: Session,
    dataset: Dataset,
    *,
    trigger: str,
    profile: str | None = None,
    job_id: int | None = None,
    actor: User | None = None,
) -> ValidationRun:
    """Dataset を再検証する。原本 ZIP は読み直さない。"""
    started = datetime.now(UTC)
    ctx = build_context(session, dataset, profile=profile)
    run_validation(ctx, checkpoint=lambda: job_service.checkpoint(session, job_id))
    job_service.checkpoint(session, job_id)
    return persist_run(
        session,
        dataset,
        ctx,
        trigger=trigger,
        started_at=started,
        job_id=job_id,
        actor=actor,
    )


def get_run(session: Session, dataset_id: int, run_id: int) -> ValidationRun:
    run = session.get(ValidationRun, run_id)
    if run is None or run.dataset_id != dataset_id:
        raise NotFoundError("Validation の実行結果が見つかりません。")
    return run


def latest_run(session: Session, dataset_id: int) -> ValidationRun | None:
    return session.scalars(
        select(ValidationRun)
        .where(ValidationRun.dataset_id == dataset_id)
        .order_by(ValidationRun.started_at.desc())
        .limit(1)
    ).first()


def issue_summary_by_code(session: Session, run_id: int) -> list[dict[str, object]]:
    """code ごとの件数。UI は既定でこの粒度で表示する（UI 設計 11章）。

    214 件を平坦に並べても作業にならないため、code でグループ化する。
    """
    rows = session.execute(
        select(
            ValidationIssue.code,
            ValidationIssue.severity,
            func.count().label("count"),
        )
        .where(ValidationIssue.run_id == run_id)
        .group_by(ValidationIssue.code, ValidationIssue.severity)
        .order_by(func.count().desc())
    ).all()

    return [
        {"code": code, "severity": severity, "count": int(count)} for code, severity, count in rows
    ]
