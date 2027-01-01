"""ファイルストア（要件40 / 設計書 Q7）。

原本 GTFS ZIP と Export 成果物を置く。現状はローカルボリュームだが、
S3 互換へ切り替えられるようにインタフェースを絞っている。

**Path Traversal 対策を必ず通す**（設計書 I-5）。保存パスは DB の
`datasets.original_file_path` に入り、後から読み出される。相対パスの正規化後に
ルート配下かを検証しないと、`../../etc/passwd` のような値で任意ファイルを
読める経路ができる。
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings
from app.errors import AppError
from app.logging import get_logger
from app.ops.maintenance import operation

logger = get_logger(__name__)

CHUNK_SIZE = 1024 * 1024


class StoragePathError(AppError):
    code = "INTERNAL_ERROR"
    http_status = 500
    message = "ファイルの保存先が不正です。"


@dataclass(frozen=True, slots=True)
class StoredFile:
    """保存済みファイル。`relative_path` を DB へ記録する。"""

    relative_path: str
    byte_size: int
    sha256: str

    @property
    def filename(self) -> str:
        return Path(self.relative_path).name


class FileStore:
    """ローカルボリューム上のファイルストア。"""

    def __init__(self, root: Path | None = None) -> None:
        self._root = (root or Path(get_settings().file_store_path)).resolve()

    @property
    def root(self) -> Path:
        return self._root

    def _resolve(self, relative_path: str) -> Path:
        """相対パスを絶対パスへ。ルート配下でなければ例外。"""
        if not relative_path:
            raise StoragePathError("保存先のパスが空です。")

        candidate = (self._root / relative_path).resolve()
        if not candidate.is_relative_to(self._root):
            logger.warning(
                "path traversal attempt blocked",
                extra={"extra_fields": {"relative_path": relative_path}},
            )
            raise StoragePathError("保存先がファイルストアの外を指しています。")
        return candidate

    # -------------------------------------------------------------------------
    def original_zip_path(self, dataset_id: int, filename: str, *, generation: str) -> str:
        """原本 ZIP の保存先（相対パス）。

        Dataset ごとにディレクトリを分け、ファイル名は正規化する。
        利用者由来のファイル名をそのままパスに使わない。

        `generation`（取り込み Job の id 等）で世代ごとに一意なパスへ分ける
        （出荷レビュー P1-1）。固定パスだと、取り込み中の新しい原本が旧原本を
        その場で上書きしてしまい、後段（Validation・原本保存）が失敗した
        ときに旧版を復元できなくなる。
        """
        safe_name = Path(filename.replace("\\", "/")).name or "gtfs.zip"
        # ディレクトリ区切りと親参照を除いた上で、さらに危険な文字を落とす
        safe_name = "".join(
            char for char in safe_name if char.isalnum() or char in "._-（）()[]　 "
        ).strip()
        if not safe_name.lower().endswith(".zip"):
            safe_name = f"{safe_name or 'gtfs'}.zip"
        safe_generation = "".join(char for char in generation if char.isalnum() or char in "._-")
        return f"datasets/{dataset_id}/original/{safe_generation}/{safe_name}"

    def export_path(self, dataset_id: int, export_id: int, filename: str) -> str:
        safe_name = Path(filename.replace("\\", "/")).name or "gtfs.zip"
        return f"datasets/{dataset_id}/exports/{export_id}/{safe_name}"

    def temp_path(self, name: str) -> Path:
        """一時ファイルの絶対パス。アップロード受信とダウンロードで使う。"""
        path = self._resolve(f"tmp/{Path(name).name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    # -------------------------------------------------------------------------
    @operation(admission=False)
    def save_stream(self, relative_path: str, chunks: Iterator[bytes]) -> StoredFile:
        """ストリームを保存し、サイズと SHA-256 を返す。"""
        destination = self._resolve(relative_path)
        destination.parent.mkdir(parents=True, exist_ok=True)

        digest = hashlib.sha256()
        written = 0

        with destination.open("wb") as handle:
            for chunk in chunks:
                digest.update(chunk)
                written += len(chunk)
                handle.write(chunk)

        return StoredFile(relative_path=relative_path, byte_size=written, sha256=digest.hexdigest())

    @operation(admission=False)
    def move_into(self, source: Path, relative_path: str) -> StoredFile:
        """一時ファイルを保存先へ移す。

        受信済みのファイルを再度読み書きしないため、大きな ZIP でも速い。
        """
        destination = self._resolve(relative_path)
        destination.parent.mkdir(parents=True, exist_ok=True)

        digest = hashlib.sha256()
        with source.open("rb") as handle:
            while chunk := handle.read(CHUNK_SIZE):
                digest.update(chunk)

        byte_size = source.stat().st_size
        shutil.move(str(source), str(destination))

        return StoredFile(
            relative_path=relative_path, byte_size=byte_size, sha256=digest.hexdigest()
        )

    def path_of(self, relative_path: str) -> Path:
        return self._resolve(relative_path)

    def exists(self, relative_path: str | None) -> bool:
        if not relative_path:
            return False
        try:
            return self._resolve(relative_path).is_file()
        except StoragePathError:
            return False

    @operation(admission=False)
    def delete(self, relative_path: str | None) -> bool:
        if not relative_path:
            return False
        try:
            path = self._resolve(relative_path)
        except StoragePathError:
            return False

        if not path.is_file():
            return False

        path.unlink()
        logger.info("stored file deleted", extra={"extra_fields": {"path": relative_path}})
        return True

    @operation(admission=False)
    def delete_dataset_files(self, dataset_id: int) -> None:
        """Dataset 配下のファイルをすべて消す。"""
        try:
            directory = self._resolve(f"datasets/{dataset_id}")
        except StoragePathError:
            return
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)


def get_file_store() -> FileStore:
    return FileStore()
