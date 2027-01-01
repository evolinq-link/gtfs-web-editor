"""GTFS 仕様レジストリ。

Parser / Writer / Validator / Export の列順 / API スキーマがすべてここを参照する
（設計書 B-3）。GTFS 仕様が変わったときの修正箇所を 1 箇所に閉じるための層。

使い方:

    from app.gtfs.spec import get_spec

    spec = get_spec("gtfs_jp_4")
    stops = spec.get_file("stops.txt")
    assert stops.field_map()["location_type"].requirement is Requirement.REQUIRED
"""

from __future__ import annotations

import functools

from app.gtfs.spec.definitions import ALL_FILES, IMPORT_ORDER
from app.gtfs.spec.profiles import (
    DEFAULT_PROFILE,
    LEGACY_JP_FILES,
    PROFILES,
    profile_for_version,
)
from app.gtfs.spec.types import (
    REQUIREMENT_SEVERITY,
    EnumValue,
    FieldSpec,
    FieldType,
    FileSpec,
    GtfsSpec,
    ReadingField,
    Requirement,
    Severity,
    Tier,
    apply_profile,
)


@functools.lru_cache(maxsize=len(PROFILES))
def get_spec(profile: str = DEFAULT_PROFILE) -> GtfsSpec:
    """プロファイルを適用した仕様を返す。

    結果はキャッシュする。列定義は不変（frozen dataclass）なので共有して安全。
    """
    if profile not in PROFILES:
        raise ValueError(
            f"未知のプロファイル: {profile}（有効な値: {', '.join(sorted(PROFILES))}）"
        )
    return apply_profile(ALL_FILES, PROFILES[profile])


def available_profiles() -> tuple[tuple[str, str], ...]:
    """`(name, label)` の一覧。`/api/spec/profiles` が使う。"""
    return tuple((p.name, p.label) for p in PROFILES.values())


__all__ = [
    "ALL_FILES",
    "DEFAULT_PROFILE",
    "IMPORT_ORDER",
    "LEGACY_JP_FILES",
    "PROFILES",
    "REQUIREMENT_SEVERITY",
    "EnumValue",
    "FieldSpec",
    "FieldType",
    "FileSpec",
    "GtfsSpec",
    "ReadingField",
    "Requirement",
    "Severity",
    "Tier",
    "available_profiles",
    "get_spec",
    "profile_for_version",
]
