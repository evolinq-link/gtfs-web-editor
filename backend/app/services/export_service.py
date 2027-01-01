"""GTFS の書き出し（設計書 G-3 / API 設計 5-3）。

Writer（`app/gtfs/writer`）が「どう書くか」を持ち、ここは「いつ・何を・誰が」を持つ。

  - 出力する版（`target_spec`）の決定
  - Export 前 Validation（既定は実行する。ERROR があっても**止めない**）
  - 成果物の保存と `sha256`
  - 履歴（`exports`）と監査ログ

**ERROR があっても既定では出力する**（設計書 G-3）。「壊れているが手元で直したい」
という実運用を塞がないためで、代わりに件数を履歴と応答に残す。禁止したい組織は
`app_settings.export.block_on_error` で切り替える。

**原本 ZIP が必要な場合は先に判定する。** 仕様として扱っていないファイル
（Tier D / 設計書 D-15）は原本から写すしかないので、原本が消えていれば
出力を始める前に断る（Job を無駄に走らせない / API 設計 5-3）。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ConflictError, NotFoundError, ValidationError
from app.gtfs.writer import export_to_zip
from app.integrations.storage import FileStore
from app.logging import get_logger
from app.models.dataset import Dataset, DatasetFile
from app.models.export import TARGET_SPECS, Export
from app.models.user import User
from app.services import audit_service, job_service, validation_service

logger = get_logger(__name__)


def list_exports(session: Session, dataset_id: int, *, limit: int = 50) -> list[Export]:
    return list(
        session.scalars(
            select(Export)
            .where(Export.dataset_id == dataset_id)
            .order_by(Export.created_at.desc(), Export.id.desc())
            .limit(limit)
        )
    )


def get_export(session: Session, dataset_id: int, export_id: int) -> Export:
    export = session.get(Export, export_id)
    if export is None or export.dataset_id != dataset_id:
        raise NotFoundError("Export が見つかりません。")
    return export


def resolve_target_spec(dataset: Dataset, requested: str | None) -> str:
    """出力する版。指定が無ければ Dataset の設定、それも無ければ第4.0版。"""
    target = requested or dataset.export_target_spec or "gtfs_jp_4"
    if target not in TARGET_SPECS:
        raise ValidationError(
            f"target_spec は {' / '.join(TARGET_SPECS)} のいずれかです。",
            details={"field": "target_spec", "value": target},
        )
    return target


def resolve_export_profile(dataset: Dataset, target_spec: str) -> str:
    """出力先仕様に合わせた検証・出力プロファイル。

    出力先が gtfs_jp_4 / gtfs_jp_3 / international のときは、Dataset の
    検証プロファイルではなく出力先のプロファイルで検証する。そうしないと
    第3版プロファイルで検証した第4.0版出力を「準拠」と誤って表示する。
    `as_imported` は特定仕様への変換ではないので Dataset のプロファイルを使う。
    """
    if target_spec in ("gtfs_jp_4", "gtfs_jp_3", "international"):
        return target_spec
    return validation_service.resolve_profile(dataset)


def check_passthrough_available(session: Session, dataset: Dataset) -> None:
    """原本 ZIP が要るのに無い場合は先に断る（API 設計 5-3）。"""
    if not dataset.has_passthrough_extensions:
        return

    unknown = session.scalar(
        select(DatasetFile.filename).where(
            DatasetFile.dataset_id == dataset.id,
            DatasetFile.present.is_(True),
            DatasetFile.recognized.is_(False),
        )
    )
    if unknown is None:
        return

    store = FileStore()
    if dataset.original_file_path is None or not store.exists(dataset.original_file_path):
        raise ConflictError(
            "検査・編集の対象外のファイル（Flex 等）を含む Dataset ですが、"
            "原本 ZIP が残っていないため出力できません。",
            code="PASSTHROUGH_UNAVAILABLE",
            details={"dataset_id": dataset.id, "file": unknown},
        )


def create_export(
    session: Session,
    dataset: Dataset,
    *,
    target_spec: str | None = None,
    skip_validation: bool = False,
    ignore_errors: bool = False,
    actor: User,
    job_id: int | None = None,
) -> Export:
    """書き出して履歴に残す。戻り値は `exports` の行。"""
    if dataset.status == "importing":
        raise ConflictError(
            "取り込み処理中は出力できません。完了を待ってください。",
            code="DATASET_BUSY",
            details={"status": dataset.status},
        )

    resolved = resolve_target_spec(dataset, target_spec)
    check_passthrough_available(session, dataset)
    profile = resolve_export_profile(dataset, resolved)

    # **出力の前に検査する**（設計書 G-3）。ERROR があっても止めないが、
    # 「何件あるものを出したか」を履歴に残す
    run = None
    # **禁止する設定の環境では「検査を省く」を受け付けない。** 省けば ERROR の
    # 件数が分からず、下の判定を素通りして出力できてしまう（設定の抜け道になる）
    block_on_error = get_settings().export_block_on_error
    if not skip_validation or block_on_error:
        run = validation_service.validate_dataset(
            session, dataset, profile=profile, trigger="pre_export", job_id=job_id
        )

        # **禁止する設定の環境だけ止める**（設計書 G-3 / `export.block_on_error`）。
        # 既定は false で、ERROR があっても出力する。`ignore_errors` は admin の
        # 明示的な指示（Router が権限を見る / API 設計 5-3）
        if block_on_error and run.error_count > 0 and not ignore_errors:
            raise ConflictError(
                f"ERROR が {run.error_count} 件あるため出力しません"
                "（この環境は ERROR での出力を禁止する設定です）。",
                code="GTFS_VALIDATION_ERROR",
                details={
                    "error_count": run.error_count,
                    "validation_run_id": run.id,
                    "hint": "管理者は ignore_errors で無視できます。",
                },
            )

    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    filename = f"{_safe_name(dataset.name)}-{stamp}.zip"

    export = Export(
        dataset_id=dataset.id,
        target_spec=resolved,
        status="running",
        filename=filename,
        validation_run_id=run.id if run else None,
        error_count=run.error_count if run else 0,
        job_id=job_id,
        created_by=actor.id,
    )
    session.add(export)
    session.flush()

    store = FileStore()
    temp = store.temp_path(f"export-{dataset.id}-{export.id}.zip")
    original = (
        store.path_of(dataset.original_file_path)
        if dataset.original_file_path and store.exists(dataset.original_file_path)
        else None
    )

    try:
        result = export_to_zip(
            session,
            dataset,
            temp,
            target_spec=resolved,
            profile=profile,
            original_zip=original if original and original.exists() else None,
            progress=lambda *_: job_service.checkpoint(session, job_id),
        )
        job_service.checkpoint(session, job_id, final=True)
        stored = store.move_into(temp, store.export_path(dataset.id, export.id, filename))
    except Exception:
        export.status = "failed"
        session.flush()
        temp.unlink(missing_ok=True)
        logger.exception(
            "export failed",
            extra={"extra_fields": {"dataset_id": dataset.id, "export_id": export.id}},
        )
        raise

    export.status = "ready"
    export.file_path = stored.relative_path
    export.byte_size = stored.byte_size
    export.sha256 = stored.sha256
    export.file_counts = dict(result.file_counts)
    export.passthrough_files = list(result.passthrough_files)
    session.flush()

    audit_service.record(
        session,
        action="EXPORT",
        actor=actor,
        dataset=dataset,
        entity_type="exports",
        entity_id=export.id,
        summary=(
            f"{resolved} で出力（{len(result.file_counts)} ファイル / "
            f"{result.total_rows} 行 / ERROR {export.error_count} 件）"
        ),
        after={
            "target_spec": resolved,
            "file_counts": export.file_counts,
            "sha256": export.sha256,
            "error_count": export.error_count,
        },
    )

    logger.info(
        "export created",
        extra={
            "extra_fields": {
                "dataset_id": dataset.id,
                "export_id": export.id,
                "target_spec": resolved,
                "rows": result.total_rows,
                "bytes": export.byte_size,
            }
        },
    )
    return export


def delete_export(session: Session, dataset_id: int, export_id: int, *, actor: User) -> Export:
    """成果物を消す。**履歴の行は残す**（何を出したかの記録に価値がある）。

    物理ファイルの削除はトランザクション確定後に呼び出し側で行う。
    """
    export = get_export(session, dataset_id, export_id)
    export.file_path = None
    export.status = "deleted"
    session.flush()

    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        dataset=session.get(Dataset, dataset_id),
        entity_type="exports",
        entity_id=export.id,
        summary=f"Export の成果物を削除（{export.filename}）",
    )
    return export


def open_export_file(session: Session, dataset_id: int, export_id: int) -> tuple[Export, Any]:
    """ダウンロード用のパス。成果物が消えていれば 404（API 設計 5-3）。"""
    export = get_export(session, dataset_id, export_id)
    if export.status != "ready" or export.file_path is None:
        raise NotFoundError("この Export の成果物は残っていません。もう一度出力してください。")

    store = FileStore()
    if not store.exists(export.file_path):
        raise NotFoundError("この Export の成果物は残っていません。もう一度出力してください。")
    return export, store.path_of(export.file_path)


def _safe_name(name: str) -> str:
    """ファイル名に使える形へ。**日本語は残す**（提出物の名前として読める）。"""
    cleaned = "".join("-" if char in '\\/:*?"<>| ' else char for char in name).strip("-")
    return cleaned[:60] or "gtfs"


__all__ = [
    "create_export",
    "delete_export",
    "get_export",
    "list_exports",
    "open_export_file",
    "resolve_export_profile",
    "resolve_target_spec",
]
