"""GTFS テストの補助。fixture ディレクトリを ZIP へ固める。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "gtfs"

FEEDS = (
    "mini_feed_jp4",
    "mini_feed_jp3",
    "mini_feed_jp2",
    "mini_feed_international",
    "mini_feed_broken",
    "mini_feed_sjis",
)


def feed_dir(name: str) -> Path:
    path = FIXTURE_ROOT / name
    if not path.is_dir():
        raise FileNotFoundError(
            f"fixture {name} がありません。"
            "`python tests/fixtures/build_fixtures.py` を実行してください。"
        )
    return path


def build_zip(name: str, destination: Path, *, subdirectory: str | None = None) -> Path:
    """fixture を ZIP にする。

    `subdirectory` を指定すると、フォルダ 1 段を挟んだ ZIP になる。
    実配布ではこの形もあるため、basename で扱えることを検証する。
    """
    source = feed_dir(name)
    destination.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.iterdir()):
            if not path.is_file():
                continue
            arcname = f"{subdirectory}/{path.name}" if subdirectory else path.name
            archive.write(path, arcname)

    return destination


def zip_bytes(name: str) -> bytes:
    source = feed_dir(name)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.iterdir()):
            if path.is_file():
                archive.write(path, path.name)
    return buffer.getvalue()


def make_zip(destination: Path, entries: dict[str, bytes | str]) -> Path:
    """任意の内容の ZIP を作る。攻撃 ZIP の生成に使う。"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            archive.writestr(name, data)
    return destination


def make_large_zip(destination: Path, *, uncompressed_size: int) -> Path:
    """ZIP Bomb 相当。圧縮率の高いデータで大きな展開後サイズを作る。"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("stops.txt", b"0" * uncompressed_size)
    return destination
