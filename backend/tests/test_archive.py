"""ZIP の安全な読み取りのテスト（要件10 / 設計書 I-3）。

**攻撃 ZIP を全て拒否すること**が M3 の受入条件である。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from app.gtfs.errors import ArchiveUnsafeError, UnsupportedMediaTypeError
from app.integrations.archive import SafeZipArchive, _validate_entry_name, looks_like_zip
from tests.gtfs_helpers import build_zip, make_large_zip, make_zip


def test_looks_like_zip() -> None:
    assert looks_like_zip(b"PK\x03\x04rest") is True
    assert looks_like_zip(b"PK\x05\x06") is True
    assert looks_like_zip(b"not a zip") is False
    assert looks_like_zip(b"") is False


def test_non_zip_is_rejected(tmp_path: Path) -> None:
    """Content-Type を信用せず先頭バイトで判定する。"""
    path = tmp_path / "fake.zip"
    path.write_bytes(b"this is definitely not a zip file")

    with pytest.raises(UnsupportedMediaTypeError):
        SafeZipArchive(path)


def test_valid_feed_can_be_read(tmp_path: Path) -> None:
    path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")

    with SafeZipArchive(path) as archive:
        names = archive.entry_names()
        assert "stops.txt" in names
        assert "trips.txt" in names
        data = archive.read("stops.txt")

    assert b"stop_id" in data


def test_feed_inside_subdirectory_is_readable(tmp_path: Path) -> None:
    """フォルダ 1 段を挟んだ ZIP。実配布ではこの形もある。"""
    path = build_zip("mini_feed_jp4", tmp_path / "nested.zip", subdirectory="gtfs")

    with SafeZipArchive(path) as archive:
        assert "stops.txt" in archive.entry_names()
        assert b"stop_id" in archive.read("stops.txt")


def test_duplicate_basenames_are_rejected(tmp_path: Path) -> None:
    path = make_zip(
        tmp_path / "duplicate.zip",
        {"a/stops.txt": "stop_id\nA\n", "b/stops.txt": "stop_id\nB\n"},
    )

    with pytest.raises(ArchiveUnsafeError) as exc_info, SafeZipArchive(path):
        pass
    assert exc_info.value.details["reason"] == "duplicate_entry"


# -----------------------------------------------------------------------------
# ZIP Slip（設計書 I-3）
# -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("entry_name", "expected_reason"),
    [
        ("../../etc/passwd", "path_traversal"),
        ("../outside.txt", "path_traversal"),
        ("/absolute/stops.txt", "absolute_path"),
        ("C:/Windows/system32/evil.txt", "drive_letter"),
    ],
)
def test_zip_slip_is_rejected(tmp_path: Path, entry_name: str, expected_reason: str) -> None:
    """**展開しない設計でも不正な名前の書庫は受け付けない。**

    実害は無いが、そうした書庫はそもそも信頼できない。
    """
    path = tmp_path / "slip.zip"
    # zipfile.writestr は名前を正規化するため、ZipInfo で直接指定する
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(zipfile.ZipInfo(entry_name), b"payload")

    with pytest.raises(ArchiveUnsafeError) as exc_info:
        SafeZipArchive(path)

    assert exc_info.value.details["reason"] == expected_reason


def test_backslash_traversal_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "slip.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(zipfile.ZipInfo("..\\..\\evil.txt"), b"payload")

    with pytest.raises(ArchiveUnsafeError) as exc_info:
        SafeZipArchive(path)

    assert exc_info.value.details["reason"] == "path_traversal"


# -----------------------------------------------------------------------------
# ZIP Bomb（設計書 I-3）
# -----------------------------------------------------------------------------
def test_too_many_entries_is_rejected(tmp_path: Path) -> None:
    path = make_zip(tmp_path / "many.zip", {f"file{index}.txt": b"x" for index in range(300)})

    with pytest.raises(ArchiveUnsafeError) as exc_info:
        SafeZipArchive(path, max_entries=200)

    assert exc_info.value.details["reason"] == "too_many_entries"


def test_declared_size_over_limit_is_rejected(tmp_path: Path) -> None:
    """ヘッダの申告サイズで早期に弾ける場合。"""
    path = make_large_zip(tmp_path / "bomb.zip", uncompressed_size=5_000_000)

    with pytest.raises(ArchiveUnsafeError) as exc_info:
        SafeZipArchive(path, max_total_size=1_000_000, max_compression_ratio=10_000_000)

    assert exc_info.value.details["reason"] == "declared_size"


def test_compression_ratio_over_limit_is_rejected(tmp_path: Path) -> None:
    """圧縮比が異常な書庫。0 の連続は極端に圧縮が効く。"""
    path = make_large_zip(tmp_path / "bomb.zip", uncompressed_size=2_000_000)

    with pytest.raises(ArchiveUnsafeError) as exc_info:
        SafeZipArchive(path, max_total_size=10_000_000_000, max_compression_ratio=200)

    assert exc_info.value.details["reason"] == "compression_ratio"


def test_extracted_size_is_enforced_while_reading(tmp_path: Path) -> None:
    """**読み出しながら累積を監視する。**

    申告値が嘘だった場合の最後の砦。ここが無いと、ヘッダを偽装した書庫で
    メモリを食い潰される。
    """
    path = make_large_zip(tmp_path / "bomb.zip", uncompressed_size=3_000_000)

    # 申告サイズと圧縮比のチェックは通す設定にして、読み出し時の判定を見る
    archive = SafeZipArchive(path, max_total_size=10_000_000_000, max_compression_ratio=10_000_000)
    archive._max_total_size = 1_000_000

    with pytest.raises(ArchiveUnsafeError) as exc_info:
        archive.read("stops.txt")

    assert exc_info.value.details["reason"] == "extracted_size"
    archive.close()


def test_nul_in_entry_name_is_rejected() -> None:
    """NUL を含むエントリ名は拒否する。

    ZIP 経由では再現できない。Python の `zipfile` は読み出し時に名前を NUL で
    打ち切るため（`"stops\\x00.txt"` → `"stops"`）、この検査には到達しない。
    それでも検査を残すのは、`zipfile` の正規化に安全性を依存させないためである。
    したがってここでは関数を直接呼んで契約を固定する。
    """
    with pytest.raises(ArchiveUnsafeError) as exc_info:
        _validate_entry_name("stops\x00.txt")

    assert exc_info.value.details["reason"] == "nul_in_entry_name"


def test_empty_entry_name_is_rejected() -> None:
    with pytest.raises(ArchiveUnsafeError) as exc_info:
        _validate_entry_name("")

    assert exc_info.value.details["reason"] == "empty_entry_name"


def test_entries_metadata(tmp_path: Path) -> None:
    path = build_zip("mini_feed_jp4", tmp_path / "feed.zip")

    with SafeZipArchive(path) as archive:
        entries = {entry.name: entry for entry in archive.entries()}

    assert "stops.txt" in entries
    assert entries["stops.txt"].declared_size > 0
