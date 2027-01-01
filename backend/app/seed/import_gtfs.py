"""手元の GTFS ZIP をコマンドラインから取り込む（要件9 / 45）。

    docker compose exec backend python -m app.seed.import_gtfs \
        --project "事業者A" --dataset "2026春ダイヤ" /data/gtfs.zip

**Worker を経由せずその場で取り込む。** 用途は 2 つある。

  1. 手元やリポジトリにある原本を初期投入する（開発・移行作業）
  2. Redis / Worker を立てずに取り込みを確かめる（障害時の切り分け）

API 経由の取り込みと**同じ Service を呼ぶ**ため、結果は完全に同じになる。
検証・監査ログ・`dataset_files` の記録もすべて同じ経路を通る。

原本 ZIP は Service が保管領域へ**移動**する。指定したファイルを動かさない
ため、ここでは一時領域へ複製してから渡す。リポジトリの中を指して実行しても
元のファイルは消えない。
"""

from __future__ import annotations

import argparse
import shutil
import sys
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import session_scope
from app.errors import AppError
from app.integrations.storage import get_file_store
from app.logging import configure_logging, get_logger
from app.models.dataset import Dataset
from app.models.operations import Job
from app.models.project import Project
from app.models.user import User
from app.services import import_service, job_service
from app.services.job_lease import execution

logger = get_logger(__name__)


def _record_failure(job_id: int | None, error: Exception) -> None:
    """受付commit後の失敗を、本体rollback後の新しいトランザクションで記録する。"""
    if job_id is None:
        return
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None or job.dataset_id is None:
            return
        dataset = session.get(Dataset, job.dataset_id)
        if dataset is None:
            return
        if isinstance(error, job_service.JobCancelledError):
            job_service.mark_canceled(session, job)
            dataset.status = "import_failed"
        else:
            import_service.fail_import(session, job=job, dataset=dataset, error=error)


def _resolve_project(session: Session, name: str, *, create: bool) -> Project:
    project = session.scalars(select(Project).where(Project.name == name)).first()
    if project is not None:
        return project

    if not create:
        raise SystemExit(f"Project '{name}' がありません。--create-project を付けると作成します。")

    project = Project(name=name)
    session.add(project)
    session.flush()
    print(f"Project '{name}' を作成しました（id={project.id}）。")
    return project


def _resolve_dataset(session: Session, project: Project, name: str) -> Dataset:
    dataset = session.scalars(
        select(Dataset).where(Dataset.project_id == project.id, Dataset.name == name)
    ).first()
    if dataset is not None:
        return dataset

    dataset = Dataset(
        project_id=project.id,
        name=name,
        source_type="upload",
        status="created",
    )
    session.add(dataset)
    session.flush()
    print(f"Dataset '{name}' を作成しました（id={dataset.id}）。")
    return dataset


@execution
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.seed.import_gtfs",
        description="手元の GTFS ZIP を取り込む（Worker を経由しない）",
    )
    parser.add_argument("zip_path", type=Path, help="GTFS ZIP のパス")
    parser.add_argument("--project", required=True, help="Project 名")
    parser.add_argument("--dataset", required=True, help="Dataset 名（無ければ作成）")
    parser.add_argument(
        "--create-project",
        action="store_true",
        help="Project が無ければ作成する",
    )
    parser.add_argument(
        "--profile",
        choices=("gtfs_jp_4", "gtfs_jp_3", "international"),
        default=None,
        help="検証プロファイル（既定は取り込み元の版から自動判定）",
    )
    parser.add_argument(
        "--keep-existing",
        action="store_true",
        help="既存データを消さずに追記する（既定は置き換え）",
    )
    parser.add_argument(
        "--actor",
        default=None,
        help="監査ログに残す実行者の username",
    )
    args = parser.parse_args(argv)

    configure_logging(level="INFO", fmt="console")

    zip_path: Path = args.zip_path
    if not zip_path.is_file():
        print(f"エラー: ファイルがありません: {zip_path}", file=sys.stderr)
        return 1

    store = get_file_store()
    # Service が原本を移動するため、指定ファイルは複製して渡す
    temp_path = store.temp_path(f"cli-{uuid.uuid4().hex}.zip")
    shutil.copy2(zip_path, temp_path)

    job_id: int | None = None
    try:
        with session_scope() as session:
            project = _resolve_project(session, args.project, create=args.create_project)
            dataset = _resolve_dataset(session, project, args.dataset)

            if args.profile:
                dataset.validation_profile = args.profile

            actor: User | None = None
            if args.actor:
                actor = session.scalars(select(User).where(User.username == args.actor)).first()
                if actor is None:
                    print(f"エラー: ユーザー '{args.actor}' が見つかりません。", file=sys.stderr)
                    return 1

            # API と同じく Job を作る。取り込みの記録が残らないと、
            # 後から「いつ何を入れたのか」を追えない（要件38）。
            job = job_service.create(
                session,
                job_type="IMPORT_ZIP",
                dataset_id=dataset.id,
                project_id=project.id,
                params={"source_type": "upload", "filename": zip_path.name, "cli": True},
                actor=actor,
            )
            job_service.mark_running(session, job.id)
            dataset.status = "importing"
            # 進捗用の別接続からJobが見えるよう、受付だけ先に確定する。
            session.commit()
            job_id = job.id

            result = import_service.run_import(
                session,
                job=job,
                dataset=dataset,
                zip_path=temp_path,
                original_filename=zip_path.name,
                actor=actor,
                store=store,
                replace=not args.keep_existing,
            )
            job_service.mark_completed(session, job, result)
            dataset_id = dataset.id
    except AppError as exc:
        _record_failure(job_id, exc)
        temp_path.unlink(missing_ok=True)
        print(f"取り込みに失敗しました: [{exc.code}] {exc.message}", file=sys.stderr)
        return 1
    except Exception as exc:
        _record_failure(job_id, exc)
        temp_path.unlink(missing_ok=True)
        logger.exception("cli import failed")
        print(f"取り込みに失敗しました: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    # トランザクションを抜けてから統計を取り直す（API 経由と同じ扱い）
    import_service.vacuum_analyze_after_import()

    print()
    print(f"取り込みました（dataset_id={dataset_id}）。")
    print(f"  判定した版   : {result['gtfs_jp_version']}（{result['version_reason']}）")
    print(f"  合計行数     : {result['total_rows']:,}")
    print(f"  所要時間     : {result['duration_s']} 秒")
    print(
        f"  検証結果     : ERROR {result['error_count']} / "
        f"WARNING {result['warning_count']} / INFO {result['info_count']}"
    )
    if result["unknown_files"]:
        print(f"  未知ファイル : {', '.join(result['unknown_files'])}（原本から素通しします）")
    print()

    if result["error_count"]:
        print("ERROR があります。閲覧・編集はできますが、Export 前に修正してください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
