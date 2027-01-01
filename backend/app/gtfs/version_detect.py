"""取り込み元の仕様版を推定する（設計書 A-5-0 / G-1）。

**これは推定であり断定ではない。** 判定結果は Dataset Detail 画面に表示し、
利用者が手動で上書きできる。判定は以下 2 つにしか影響させない。

  1. Validation プロファイルの初期値
  2. `jp_parent_route_id` の解釈警告（版によって意味が異なる）

**データそのものの変換には使わない**（要件51-4）。版が違うからといって値を
書き換えると、元の GTFS へ戻せなくなる。
"""

from __future__ import annotations

from dataclasses import dataclass

# 版ごとに特徴的なファイル
ROUTES_JP = "routes_jp.txt"
PATTERN_JP = "pattern_jp.txt"
AGENCY_JP = "agency_jp.txt"
OFFICE_JP = "office_jp.txt"
TRANSLATIONS = "translations.txt"
FARE_ATTRIBUTES = "fare_attributes.txt"

LEGACY_JP_FILES = frozenset({ROUTES_JP, PATTERN_JP, AGENCY_JP, OFFICE_JP})

# trips.txt に現れる JP 拡張列
JP_TRIP_COLUMNS = frozenset(
    {"jp_pattern_id", "jp_trip_desc", "jp_trip_desc_symbol", "jp_office_id"}
)
JP_ROUTE_COLUMNS = frozenset({"jp_parent_route_id"})


@dataclass(frozen=True, slots=True)
class VersionDetection:
    version: str
    # 判定理由。UI に出して利用者が妥当性を判断できるようにする
    reason: str
    confident: bool


def detect_version(
    *,
    filenames: frozenset[str],
    trips_columns: frozenset[str] = frozenset(),
    routes_columns: frozenset[str] = frozenset(),
) -> VersionDetection:
    """ファイル構成と列構成から版を推定する。

    判定順は「より古い版に固有のもの」から見る。新しい版のデータに古い版の
    ファイルが混ざることはあるが、逆は起こらないため。
    """
    has_jp_trip_columns = bool(trips_columns & JP_TRIP_COLUMNS)
    has_jp_route_columns = bool(routes_columns & JP_ROUTE_COLUMNS)

    # --- 初版 / 第2版 ---------------------------------------------------------
    # routes_jp.txt は第3版で pattern_jp.txt に統合され消滅した
    if ROUTES_JP in filenames:
        return VersionDetection(
            version="jp_2",
            reason=f"{ROUTES_JP} が含まれています（第3版で廃止されたファイル）。",
            confident=True,
        )

    # --- 第3版 ---------------------------------------------------------------
    if PATTERN_JP in filenames:
        return VersionDetection(
            version="jp_3",
            reason=f"{PATTERN_JP} が含まれています（第3版のファイル）。",
            confident=True,
        )

    if AGENCY_JP in filenames or OFFICE_JP in filenames:
        present = sorted(filenames & {AGENCY_JP, OFFICE_JP})
        return VersionDetection(
            version="jp_3",
            reason=f"{'・'.join(present)} が含まれています（第4.0版では作成不要）。",
            confident=True,
        )

    # --- 第4.0版 -------------------------------------------------------------
    # JP 拡張ファイルが無く、GTFS-JP が必須とするファイルが揃っている
    if TRANSLATIONS in filenames and FARE_ATTRIBUTES in filenames:
        detail = "translations.txt と fare_attributes.txt があり、JP 拡張ファイルがありません。"
        if has_jp_trip_columns or has_jp_route_columns:
            detail += " trips / routes に JP 拡張列があります。"
        return VersionDetection(version="jp_4", reason=detail, confident=True)

    # --- 国際標準 -------------------------------------------------------------
    # GTFS-JP が必須とするものが無く、JP 拡張列も一切無い
    if (
        TRANSLATIONS not in filenames
        and FARE_ATTRIBUTES not in filenames
        and not has_jp_trip_columns
        and not has_jp_route_columns
    ):
        return VersionDetection(
            version="international",
            reason=(
                "translations.txt も fare_attributes.txt も無く、JP 拡張列もありません"
                "（GTFS 国際標準のフィードと判断）。"
            ),
            confident=True,
        )

    # --- 判定不能 -------------------------------------------------------------
    hints: list[str] = []
    if TRANSLATIONS in filenames:
        hints.append("translations.txt あり")
    if FARE_ATTRIBUTES in filenames:
        hints.append("fare_attributes.txt あり")
    if has_jp_trip_columns:
        hints.append("trips に JP 拡張列あり")
    if has_jp_route_columns:
        hints.append("routes に JP 拡張列あり")

    return VersionDetection(
        version="unknown",
        reason=(
            "版を特定できませんでした（"
            + ("、".join(hints) if hints else "手がかりとなるファイル・列がありません")
            + "）。Dataset の設定から手動で指定できます。"
        ),
        confident=False,
    )


def uses_legacy_jp_extensions(filenames: frozenset[str]) -> frozenset[str]:
    """含まれている旧版 JP 拡張ファイル。`JP_DEPRECATED_EXTENSION_FILE` に使う。"""
    return filenames & LEGACY_JP_FILES
