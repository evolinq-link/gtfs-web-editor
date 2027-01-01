"""ZIP の安全な読み取り（要件10 / 設計書 I-3）。

**「展開しない」設計が本質的な対策である。**
ZIP Slip はファイルシステムへ書き出すから起こる。`zipfile.open()` のストリームを
CSV パーサへ直結し、一時ディレクトリへの展開工程そのものを作らない。

ZIP Bomb は「ヘッダの申告サイズを信用しない」ことで防ぐ。読み出しながら
累積サイズを監視し、上限を超えた時点で中断する。
"""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings
from app.gtfs.errors import ArchiveUnsafeError, UnsupportedMediaTypeError
from app.logging import get_logger

logger = get_logger(__name__)

# ZIP のマジックバイト。Content-Type を信用しない（設計書 I-3）
ZIP_MAGIC = b"PK\x03\x04"
# 空の ZIP と、書庫の途中で始まる形式
ZIP_MAGIC_EMPTY = b"PK\x05\x06"
ZIP_MAGIC_SPANNED = b"PK\x07\x08"

# 読み出しの単位。大きすぎるとメモリを使い、小さすぎると遅い
CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class ArchiveEntry:
    name: str
    compressed_size: int
    declared_size: int


def looks_like_zip(head: bytes) -> bool:
    """先頭バイトが ZIP かどうか。"""
    return head.startswith((ZIP_MAGIC, ZIP_MAGIC_EMPTY, ZIP_MAGIC_SPANNED))


def _decode_entry_name(info: zipfile.ZipInfo) -> str:
    """エントリ名を復元する。

    ZIP のエントリ名は UTF-8 フラグが立っていなければ CP437 として読まれる。
    日本語ファイル名が化けることがあるが、GTFS のファイル名は ASCII なので、
    CP437 → CP932 の再解釈を試して ASCII 名に一致させる。
    """
    name = info.filename
    if info.flag_bits & 0x800:
        # UTF-8 フラグあり。そのまま
        return name

    try:
        # zipfile は CP437 でデコードしている。元のバイト列へ戻して CP932 で読む
        return name.encode("cp437").decode("cp932")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def entry_basename(info: zipfile.ZipInfo) -> str:
    """ZIP エントリの表示名をデコードし、ディレクトリを除いたファイル名を返す。"""
    return Path(_decode_entry_name(info).replace("\\", "/")).name


def _validate_entry_name(name: str) -> None:
    """ZIP Slip 対策（設計書 I-3）。

    展開しない設計なので実害は無いが、不正な名前を持つ書庫はそもそも
    信頼できないため受け付けない。
    """
    if not name:
        raise ArchiveUnsafeError("empty_entry_name", "空のエントリ名を含んでいます。")

    if "\x00" in name:
        raise ArchiveUnsafeError("nul_in_entry_name", "エントリ名に NUL が含まれています。")

    normalized = name.replace("\\", "/")

    if normalized.startswith("/"):
        raise ArchiveUnsafeError(
            "absolute_path", f"絶対パスのエントリを含んでいます: {name}", entry=name
        )

    # ドライブレター（Windows 由来）
    if len(normalized) >= 2 and normalized[1] == ":":
        raise ArchiveUnsafeError(
            "drive_letter", f"ドライブレター付きのエントリを含んでいます: {name}", entry=name
        )

    if ".." in Path(normalized).parts:
        raise ArchiveUnsafeError(
            "path_traversal", f"上位ディレクトリを指すエントリを含んでいます: {name}", entry=name
        )


def _validate_entry_type(info: zipfile.ZipInfo) -> None:
    """通常ファイルとディレクトリ以外を拒否する。

    シンボリックリンク相当（外部属性の上位ビット）を弾く。
    """
    if info.is_dir():
        return

    # UNIX の st_mode は external_attr の上位 16 bit にある
    unix_mode = info.external_attr >> 16
    if unix_mode:
        file_type = unix_mode & 0o170000
        # 0o100000 = 通常ファイル
        if file_type not in (0, 0o100000):
            raise ArchiveUnsafeError(
                "non_regular_entry",
                f"通常ファイル以外のエントリを含んでいます: {info.filename}",
                entry=info.filename,
            )


class SafeZipArchive:
    """検証つきの ZIP 読み取り。

    使い方:

        with SafeZipArchive(path) as archive:
            for name in archive.entry_names():
                data = archive.read(name)
    """

    def __init__(
        self,
        path: Path,
        *,
        max_entries: int | None = None,
        max_total_size: int | None = None,
        max_compression_ratio: int | None = None,
    ) -> None:
        settings = get_settings()
        self._max_entries = max_entries or settings.gtfs_max_entries
        self._max_total_size = max_total_size or settings.gtfs_max_extracted_size
        self._max_ratio = max_compression_ratio or settings.gtfs_max_compression_ratio

        self._path = path
        self._total_read = 0

        with path.open("rb") as handle:
            head = handle.read(4)
        if not looks_like_zip(head):
            raise UnsupportedMediaTypeError(
                "ZIP ファイルではありません。GTFS は ZIP 形式で配布されます。"
            )

        if not zipfile.is_zipfile(path):
            raise UnsupportedMediaTypeError("ZIP ファイルとして開けません。")

        self._zip = zipfile.ZipFile(path)
        try:
            self._entries = self._collect_entries()
        except Exception:
            self._zip.close()
            raise

    def _collect_entries(self) -> dict[str, zipfile.ZipInfo]:
        infos = self._zip.infolist()

        file_infos = [info for info in infos if not info.is_dir()]
        if len(file_infos) > self._max_entries:
            raise ArchiveUnsafeError(
                "too_many_entries",
                f"ZIP 内のファイル数が上限（{self._max_entries}）を超えています"
                f"（{len(file_infos)} 件）。",
                entry_count=len(file_infos),
                limit=self._max_entries,
            )

        declared_total = 0
        entries: dict[str, zipfile.ZipInfo] = {}

        for info in infos:
            _validate_entry_name(info.filename)
            _validate_entry_type(info)

            if info.is_dir():
                continue

            declared_total += info.file_size

            # 圧縮比。ヘッダの申告値なので信用しきらないが、
            # 明らかに異常なものは開く前に弾ける。
            if info.compress_size > 0:
                ratio = info.file_size / info.compress_size
                if ratio > self._max_ratio:
                    raise ArchiveUnsafeError(
                        "compression_ratio",
                        f"圧縮比が異常です（{ratio:.0f}:1、上限 {self._max_ratio}:1）: "
                        f"{info.filename}",
                        entry=info.filename,
                        ratio=round(ratio, 1),
                        limit=self._max_ratio,
                    )

            # GTFS に入れ子 ZIP は不要。展開もしないので未知ファイルとして扱うが、
            # 名前だけ記録しておく。
            basename = entry_basename(info)
            # 同名 basename があると片方が黙って上書きされるため拒否する。
            if basename in entries:
                raise ArchiveUnsafeError(
                    "duplicate_entry",
                    f"同名のファイルが複数含まれています: {basename}",
                    entry=basename,
                )
            entries[basename] = info

        if declared_total > self._max_total_size:
            raise ArchiveUnsafeError(
                "declared_size",
                f"展開後の合計サイズ（申告値 {declared_total / 1e9:.1f}GB）が上限"
                f"（{self._max_total_size / 1e9:.1f}GB）を超えています。",
                declared_bytes=declared_total,
                limit=self._max_total_size,
            )

        return entries

    def entry_names(self) -> tuple[str, ...]:
        """ZIP 内のファイル名（ディレクトリ部分を除いた basename）。"""
        return tuple(sorted(self._entries))

    def entries(self) -> tuple[ArchiveEntry, ...]:
        return tuple(
            ArchiveEntry(
                name=name,
                compressed_size=info.compress_size,
                declared_size=info.file_size,
            )
            for name, info in sorted(self._entries.items())
        )

    def has(self, name: str) -> bool:
        return name in self._entries

    def read(self, name: str) -> bytes:
        """1 エントリを読む。**読み出しながら累積サイズを監視する。**

        ヘッダの申告サイズを信用せず実測で打ち切るのが ZIP Bomb 対策の要点。
        """
        info = self._entries.get(name)
        if info is None:
            raise KeyError(name)

        chunks: list[bytes] = []
        read_for_entry = 0

        with self._zip.open(info) as stream:
            while True:
                chunk = stream.read(CHUNK_SIZE)
                if not chunk:
                    break

                read_for_entry += len(chunk)
                self._total_read += len(chunk)

                if self._total_read > self._max_total_size:
                    raise ArchiveUnsafeError(
                        "extracted_size",
                        f"展開後の合計サイズが上限"
                        f"（{self._max_total_size / 1e9:.1f}GB）を超えました。",
                        read_bytes=self._total_read,
                        limit=self._max_total_size,
                    )

                # 実測での圧縮比。申告値が嘘だった場合の最後の砦。
                if info.compress_size > 0:
                    actual_ratio = read_for_entry / info.compress_size
                    if actual_ratio > self._max_ratio:
                        raise ArchiveUnsafeError(
                            "compression_ratio",
                            f"展開中に圧縮比が上限（{self._max_ratio}:1）を超えました: {name}",
                            entry=name,
                            ratio=round(actual_ratio, 1),
                            limit=self._max_ratio,
                        )

                chunks.append(chunk)

        return b"".join(chunks)

    def iter_read(self, name: str) -> Iterator[bytes]:
        """将来のストリーミング Parser 用。現状の CSV Reader は bytes を受ける。"""
        info = self._entries[name]
        with self._zip.open(info) as stream:
            while chunk := stream.read(CHUNK_SIZE):
                self._total_read += len(chunk)
                if self._total_read > self._max_total_size:
                    raise ArchiveUnsafeError(
                        "extracted_size",
                        "展開後の合計サイズが上限を超えました。",
                        read_bytes=self._total_read,
                    )
                yield chunk

    def close(self) -> None:
        self._zip.close()

    def __enter__(self) -> SafeZipArchive:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
