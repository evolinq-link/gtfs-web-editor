"""Collect unreferenced artifact generations while writers are excluded. Default: dry run."""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_session_factory
from app.ops.maintenance import backup_lock


def collect(db: Session, root: Path, *, apply: bool = False) -> list[str]:
    references = set(
        db.scalars(
            text("""
        SELECT original_file_path FROM datasets WHERE original_file_path IS NOT NULL
        UNION SELECT file_path FROM exports WHERE file_path IS NOT NULL
    """)
        )
    )
    candidates: list[str] = []
    for category in ("original", "exports"):
        for path in root.glob(f"datasets/*/{category}/**/*"):
            if (
                not path.is_file()
                or path.is_symlink()
                or not path.resolve().is_relative_to(root.resolve())
            ):
                continue
            relative = path.relative_to(root).as_posix()
            if relative in references or path.stat().st_mtime > time.time() - 86400:
                continue
            candidates.append(relative)
            if apply:
                path.unlink()
    return candidates


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with backup_lock(), get_session_factory()() as db:
        for path in collect(db, Path(get_settings().file_store_path), apply=args.apply):
            print(path)


if __name__ == "__main__":
    main()
