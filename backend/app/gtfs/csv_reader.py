"""GTFS CSV の読み取り（要件11 / 設計書 G-2）。

対応するもの:
  - UTF-8 / UTF-8 BOM
  - CRLF / LF / CR
  - quoted CSV（`"経由地,経由地"` のようにカンマを含む値）
  - 空文字と NULL 相当（空白のみの値も値なしとして扱う）
  - 未知列（破棄せず `extra_fields` へ回す / 要件6）
  - Shift_JIS（CP932）へのフォールバック

**Shift_JIS を受けるのは意図的である。** GTFS 仕様は UTF-8 だが、日本の実データには
Excel で保存した CP932 のフィードが存在する。読めずに弾くとデータが取り込めない。
検出したエンコーディングは `dataset_files.encoding` に記録し、Validation で
WARNING を出して利用者に知らせる。
"""

from __future__ import annotations

import codecs
import csv
import io
from collections.abc import Iterator
from dataclasses import dataclass, field

from app.gtfs.errors import GtfsParseError

# BOM
UTF8_BOM = b"\xef\xbb\xbf"

# csv モジュールの既定はフィールド長 128KB 程度で足りるが、
# 壊れたファイルで巨大な 1 フィールドが来たときにメモリを食い潰さないよう上限を設ける。
MAX_FIELD_SIZE = 1_048_576

csv.field_size_limit(MAX_FIELD_SIZE)


@dataclass(slots=True)
class FileMeta:
    """1 ファイルの読み取り結果のメタ情報。`dataset_files` に記録する。"""

    filename: str
    encoding: str
    newline: str
    # **元の列順そのまま。** Export の列並びの基準になる（設計書 E-4）
    header_columns: list[str] = field(default_factory=list)
    # spec に無く extra_fields へ回した列
    unknown_columns: list[str] = field(default_factory=list)
    # spec にあるが元ファイルに無かった列
    missing_columns: list[str] = field(default_factory=list)
    row_count: int = 0
    byte_size: int = 0
    # 列数がヘッダと合わない行（行番号のリスト。上限つき）
    malformed_lines: list[int] = field(default_factory=list)
    duplicate_columns: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Row:
    """1 行。既知列は `values`、未知列は `extra` に入る。"""

    line_number: int
    values: dict[str, str | None]
    extra: dict[str, str]


def detect_encoding(data: bytes) -> str:
    """バイト列からエンコーディングを推定する。

    BOM があれば `utf-8-sig`。無ければ UTF-8 として解釈できるかを試し、
    できなければ CP932 とみなす。

    **末尾で途切れた多バイト文字を UTF-8 違反と見なしてはいけない。**
    判定は先頭の一部だけを見るため、その境界が「あ」の 3 バイトの途中に
    落ちることがある。素朴に `bytes.decode("utf-8")` すると、正しい UTF-8 の
    ファイルが CP932 と誤判定され、全体の復号で失敗する。増分デコーダに
    `final=False` で渡し、末尾の不完全なバイト列を保留させて避ける。
    """
    if data.startswith(UTF8_BOM):
        return "utf-8-sig"

    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        decoder.decode(data, final=False)
    except UnicodeDecodeError:
        return "cp932"
    return "utf-8"


def decode_text(data: bytes, filename: str, preferred: str) -> tuple[str, str]:
    """全体を復号する。戻り値は (本文, 実際に使ったエンコーディング)。

    推定が外れることはある（判定に使う範囲に非 ASCII が無く、後半だけに
    CP932 の文字が現れるファイルなど）。**推定を信じて失敗するより、
    もう一方の候補も試す。** 取り込めないフィードを減らすことが目的である。
    """
    candidates = [preferred]
    candidates += [name for name in ("utf-8", "cp932") if name != preferred]

    for encoding in candidates:
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue

    raise GtfsParseError(
        f"{filename} の文字コードを判別できません（UTF-8 でも CP932 でもない）。",
        filename=filename,
    )


def detect_newline(data: bytes) -> str:
    """改行の種類。Export で元の形に戻すために記録する。"""
    if b"\r\n" in data:
        return "CRLF"
    if b"\n" in data:
        return "LF"
    if b"\r" in data:
        return "CR"
    # 1 行だけで改行が無いファイル。GTFS 推奨に合わせて CRLF とする
    return "CRLF"


def normalize_value(raw: str | None) -> str | None:
    """CSV の値を正規化する（設計書 G-2）。

    空文字と空白のみは None（値なし）にする。GTFS では「空欄」と
    「列が存在しない」がどちらも値なしを意味するため、区別しない。
    """
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped if stripped else None


def normalize_header(raw: str) -> str:
    """列名を正規化する。BOM と前後の空白を除く。

    BOM 付きファイルの先頭列は `"\\ufeffstop_id"` になりうる。ここで落とさないと
    列名が一致せず、全列が未知列として扱われてしまう。
    """
    return raw.replace("﻿", "").strip()


class GtfsCsvFile:
    """1 つの GTFS CSV を読む。

    ストリームで読むことが重要である。`stop_times.txt` は数百万行になるため、
    全行をリストに読み込む実装は避ける（要件36）。
    """

    def __init__(
        self,
        filename: str,
        data: bytes,
        *,
        known_columns: frozenset[str],
        max_malformed_records: int = 100,
    ) -> None:
        self.filename = filename
        self.known_columns = known_columns
        self._max_malformed_records = max_malformed_records

        text, encoding = decode_text(data, filename, detect_encoding(data[:4096]))

        self.meta = FileMeta(
            filename=filename,
            encoding=encoding,
            newline=detect_newline(data[:65536]),
            byte_size=len(data),
        )

        # newline="" にすることで、csv モジュールが引用符内の改行を正しく扱える
        self._stream = io.StringIO(text, newline="")
        self._reader = csv.reader(self._stream)
        self._header_slots: list[str | None] = []
        self._header = self._read_header()

    def _read_header(self) -> list[str]:
        try:
            raw_header = next(self._reader)
        except StopIteration:
            # 空ファイル。GTFS では正当ではないが、Validation の指摘として扱う
            self.meta.header_columns = []
            self._header_slots = []
            return []

        normalized = [normalize_header(name) for name in raw_header]
        # 末尾の空列（末尾カンマ）は落とすが、途中の空列は位置を保つ。
        # 途中の空列を詰めると、データ行の列が 1 つずつずれて別の列へ入る。
        while normalized and not normalized[-1]:
            normalized.pop()
        self._header_slots = [name or None for name in normalized]
        header = [name for name in normalized if name]

        self.meta.header_columns = list(header)

        seen: set[str] = set()
        for name in header:
            if name in seen:
                self.meta.duplicate_columns.append(name)
            seen.add(name)

        self.meta.unknown_columns = [name for name in header if name not in self.known_columns]
        self.meta.missing_columns = sorted(self.known_columns - set(header))

        return header

    @property
    def header(self) -> list[str]:
        return list(self._header)

    def rows(self) -> Iterator[Row]:
        """1 行ずつ返す。列数がヘッダと合わない行は記録して読み進める。

        壊れた 1 行でファイル全体を失わないことが重要である（設計書 G-1）。
        """
        if not self._header:
            return

        slots = self._header_slots
        header_length = len(slots)

        # 列名の振り分けを**ヘッダで一度だけ**決める。行ごとに
        # `name in known_columns` を引くと、数百万行 × 列数の集合参照になる
        # （stop_times で実測 700 万回）。位置と名前の対応だけを持つ。
        # 空欄のヘッダ列は名前が無いので位置だけ確保し、読み飛ばす。
        known_slots = [
            (index, name)
            for index, name in enumerate(slots)
            if name is not None and name in self.known_columns
        ]
        extra_slots = [
            (index, name)
            for index, name in enumerate(slots)
            if name is not None and name not in self.known_columns
        ]

        for raw_row in self._reader:
            # csv.reader は行番号を 1 起点で数える（ヘッダを含む）
            line_number = self._reader.line_num

            # 完全な空行は無視する（末尾の改行など）
            if not raw_row or all(cell.strip() == "" for cell in raw_row):
                continue

            if len(raw_row) != header_length:
                if len(self.meta.malformed_lines) < self._max_malformed_records:
                    self.meta.malformed_lines.append(line_number)
                # 短い行は不足分を None、長い行は余りを捨てる。
                # 「読めるところまで読む」方針（要件12 の指摘として報告する）。
                raw_row = (raw_row + [""] * header_length)[:header_length]

            values = {name: normalize_value(raw_row[index]) for index, name in known_slots}
            # **未知列は破棄しない**（要件6）。空文字も保持する
            # （元ファイルに列があった事実を Export で再現するため）。
            extra = {name: raw_row[index].strip() for index, name in extra_slots}

            self.meta.row_count += 1
            yield Row(line_number=line_number, values=values, extra=extra)

    def close(self) -> None:
        self._stream.close()

    def __enter__(self) -> GtfsCsvFile:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
