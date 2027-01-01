"""GTFS CSV の読み取りテスト（要件11）。"""

from __future__ import annotations

import pytest

from app.gtfs.csv_reader import GtfsCsvFile, detect_encoding, detect_newline, normalize_value

KNOWN = frozenset({"stop_id", "stop_name", "stop_lat", "stop_lon"})


def read_rows(data: bytes, known: frozenset[str] = KNOWN) -> tuple[list, GtfsCsvFile]:
    csv_file = GtfsCsvFile("stops.txt", data, known_columns=known)
    rows = list(csv_file.rows())
    return rows, csv_file


# -----------------------------------------------------------------------------
def test_detect_encoding_utf8() -> None:
    assert detect_encoding(b"stop_id\n") == "utf-8"


def test_detect_encoding_bom() -> None:
    assert detect_encoding(b"\xef\xbb\xbfstop_id\n") == "utf-8-sig"


def test_detect_encoding_cp932() -> None:
    """Shift_JIS を受けるのは意図的（日本の実データに存在する）。"""
    assert detect_encoding("停留所".encode("cp932")) == "cp932"


@pytest.mark.parametrize(
    ("data", "expected"),
    [(b"a\r\nb", "CRLF"), (b"a\nb", "LF"), (b"a\rb", "CR"), (b"a", "CRLF")],
)
def test_detect_newline(data: bytes, expected: str) -> None:
    assert detect_newline(data) == expected


@pytest.mark.parametrize(
    ("raw", "expected"), [(None, None), ("", None), ("   ", None), (" a ", "a"), ("a", "a")]
)
def test_normalize_value(raw: str | None, expected: str | None) -> None:
    """空文字と空白のみは値なし（設計書 G-2）。"""
    assert normalize_value(raw) == expected


# -----------------------------------------------------------------------------
def test_bom_is_stripped_from_first_column() -> None:
    """**BOM を落とさないと全列が未知列になる。**

    BOM 付きファイルの先頭列名は "\\ufeffstop_id" になる。
    """
    data = "﻿stop_id,stop_name\r\nS1,駅前\r\n".encode()
    rows, csv_file = read_rows(data)

    assert csv_file.meta.header_columns == ["stop_id", "stop_name"]
    assert csv_file.meta.unknown_columns == []
    assert rows[0].values["stop_id"] == "S1"


def test_crlf_and_lf_both_work() -> None:
    for newline, expected in (("\r\n", "CRLF"), ("\n", "LF")):
        data = f"stop_id,stop_name{newline}S1,駅前{newline}".encode()
        rows, csv_file = read_rows(data)
        assert csv_file.meta.newline == expected
        assert rows[0].values["stop_name"] == "駅前"


def test_quoted_value_with_comma() -> None:
    """カンマを含む値（実データの行先で頻出）。"""
    data = 'stop_id,stop_name\r\nS1,"市役所前,北口"\r\n'.encode()
    rows, _ = read_rows(data)

    assert rows[0].values["stop_name"] == "市役所前,北口"


def test_quoted_value_with_newline() -> None:
    data = 'stop_id,stop_name\r\nS1,"1 行目\r\n2 行目"\r\n'.encode()
    rows, _ = read_rows(data)

    assert rows[0].values["stop_name"] == "1 行目\r\n2 行目"


def test_empty_values_become_none() -> None:
    data = b"stop_id,stop_name,stop_lat\r\nS1,,\r\n"
    rows, _ = read_rows(data)

    assert rows[0].values["stop_name"] is None
    assert rows[0].values["stop_lat"] is None


def test_interior_empty_header_keeps_column_positions() -> None:
    """途中に空の列名があっても、データ列がずれない。"""
    data = "stop_id,,stop_name\r\nS1,x,駅前\r\n".encode()

    rows, csv_file = read_rows(data)

    assert rows[0].values["stop_id"] == "S1"
    assert rows[0].values["stop_name"] == "駅前"
    assert csv_file.meta.malformed_lines == []


def test_trailing_empty_header_column_is_ignored() -> None:
    data = "stop_id,stop_name,\r\nS1,駅前\r\n".encode()

    rows, csv_file = read_rows(data)

    assert rows[0].values["stop_name"] == "駅前"
    assert csv_file.meta.malformed_lines == []


def test_unknown_columns_are_preserved() -> None:
    """**未知列を破棄しない**（要件6）。ラウンドトリップの前提。"""
    data = "stop_id,stop_name,memo,custom_field\r\nS1,駅前,のりば1,X\r\n".encode()
    rows, csv_file = read_rows(data)

    assert csv_file.meta.unknown_columns == ["memo", "custom_field"]
    assert rows[0].extra == {"memo": "のりば1", "custom_field": "X"}
    assert "memo" not in rows[0].values


def test_header_order_is_recorded() -> None:
    """元の列順を記録する。Export の列並びの基準になる（設計書 E-4）。"""
    data = "stop_lon,stop_id,stop_name\r\n139.0,S1,駅前\r\n".encode()
    _, csv_file = read_rows(data)

    assert csv_file.meta.header_columns == ["stop_lon", "stop_id", "stop_name"]


def test_missing_columns_are_recorded() -> None:
    data = "stop_id,stop_name\r\nS1,駅前\r\n".encode()
    _, csv_file = read_rows(data)

    assert set(csv_file.meta.missing_columns) == {"stop_lat", "stop_lon"}


def test_duplicate_columns_are_recorded() -> None:
    data = "stop_id,stop_name,stop_name\r\nS1,駅前,別名\r\n".encode()
    _, csv_file = read_rows(data)

    assert csv_file.meta.duplicate_columns == ["stop_name"]


def test_short_row_is_padded_and_recorded() -> None:
    """**壊れた 1 行でファイル全体を失わない**（設計書 G-1）。"""
    data = "stop_id,stop_name,stop_lat\r\nS1,駅前,35.0\r\nS2,駅裏\r\nS3,南口,35.2\r\n".encode()
    rows, csv_file = read_rows(data)

    assert len(rows) == 3
    assert csv_file.meta.malformed_lines == [3]
    assert rows[1].values["stop_lat"] is None
    # 後続の行は普通に読める
    assert rows[2].values["stop_lat"] == "35.2"


def test_long_row_is_truncated_and_recorded() -> None:
    data = "stop_id,stop_name\r\nS1,駅前,余分,さらに余分\r\n".encode()
    rows, csv_file = read_rows(data)

    assert len(rows) == 1
    assert csv_file.meta.malformed_lines == [2]


def test_blank_lines_are_skipped() -> None:
    data = "stop_id,stop_name\r\nS1,駅前\r\n\r\n\r\nS2,駅裏\r\n".encode()
    rows, csv_file = read_rows(data)

    assert len(rows) == 2
    assert csv_file.meta.row_count == 2


def test_cp932_content_is_decoded() -> None:
    data = "stop_id,stop_name\r\nS1,市役所前\r\n".encode("cp932")
    rows, csv_file = read_rows(data)

    assert csv_file.meta.encoding == "cp932"
    assert rows[0].values["stop_name"] == "市役所前"


def test_empty_file_yields_no_rows() -> None:
    rows, csv_file = read_rows(b"")

    assert rows == []
    assert csv_file.meta.header_columns == []


def test_header_only_file_yields_no_rows() -> None:
    rows, csv_file = read_rows(b"stop_id,stop_name\r\n")

    assert rows == []
    assert csv_file.meta.row_count == 0


def test_line_numbers_include_header() -> None:
    """行番号は 1 起点でヘッダを含む。Validation の指摘で位置を示すため。"""
    data = b"stop_id,stop_name\r\nS1,a\r\nS2,b\r\n"
    rows, _ = read_rows(data)

    assert [row.line_number for row in rows] == [2, 3]


# -----------------------------------------------------------------------------
# エンコーディング判定の境界
# -----------------------------------------------------------------------------
def test_utf8_split_multibyte_at_sample_boundary_is_still_utf8() -> None:
    """**判定範囲の末尾で多バイト文字が途切れても UTF-8 と判定すること。**

    判定は先頭の一部（4096 バイト）しか見ないため、その境界が「あ」の
    3 バイトの途中に落ちることがある。ここで CP932 と誤判定すると、
    正しい UTF-8 のフィードが「文字コードを判別できません」で丸ごと弾かれる。
    実データは日本語を含む大きなファイルなので、これは必ず踏む。
    """
    # 「あ」は UTF-8 で 3 バイト。境界を意図的に文字の途中へ落とす
    sample = ("x" * 4095 + "あ").encode("utf-8")[:4096]

    assert detect_encoding(sample) == "utf-8"


def test_large_utf8_file_with_japanese_is_read() -> None:
    """4096 バイトを超える日本語入りファイルが読めること（上と同じ問題の統合版）。"""
    lines = ["stop_id,stop_name"]
    lines += [f"S{index},停留所{index}丁目" for index in range(400)]
    data = ("\r\n".join(lines) + "\r\n").encode("utf-8")
    assert len(data) > 4096

    rows, csv_file = read_rows(data)

    assert csv_file.meta.encoding == "utf-8"
    assert len(rows) == 400
    assert rows[-1].values["stop_name"] == "停留所399丁目"


def test_cp932_beyond_the_sample_window_is_still_read() -> None:
    """判定範囲は ASCII だけで、CP932 の文字が後半に現れるファイル。

    推定が外れても、もう一方の候補で復号を試みるため読める。
    """
    padding = "\r\n".join(f"S{index},stop{index}" for index in range(600))
    body = f"stop_id,stop_name\r\n{padding}\r\nSX,市役所前\r\n"
    data = body.encode("cp932")
    assert detect_encoding(data[:4096]) == "utf-8"

    rows, csv_file = read_rows(data)

    assert csv_file.meta.encoding == "cp932"
    assert rows[-1].values["stop_name"] == "市役所前"


def test_undecodable_bytes_are_reported() -> None:
    """UTF-8 でも CP932 でもないバイト列は、ファイル名付きで報告する。"""
    from app.gtfs.errors import GtfsParseError

    # CP932 でも未定義になるバイト列
    data = b"stop_id,stop_name\r\nS1,\x81\x20\xfd\xfe\r\n"

    with pytest.raises(GtfsParseError) as exc_info:
        read_rows(data)

    assert exc_info.value.details["filename"] == "stops.txt"
