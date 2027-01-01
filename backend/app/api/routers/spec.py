"""仕様メタデータ（API 設計 6-10）。

Dataset に依存しないため `/api/spec/...` に置く。プロファイルはクエリで
指定し、既定は設定値（新規 Import 時の既定プロファイル）にする。
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import CurrentAuth
from app.api.schemas.spec import (
    ColumnRead,
    EnumValueRead,
    ProfileListResponse,
    ProfileRead,
    ReadingFieldRead,
    TableSpecListResponse,
    TableSpecRead,
)
from app.config import get_settings
from app.errors import NotFoundError
from app.gtfs.spec import available_profiles, get_spec
from app.gtfs.spec.types import FieldSpec, FileSpec
from app.gtfs.tables import TABLES, TableInfo, get_table
from app.repositories.list_query import allowed_op_names

router = APIRouter(prefix="/api/spec", tags=["spec"])

LangParam = Query(
    default="ja",
    pattern="^(ja|en)$",
    description=(
        "表示名の言語。**訳が無いときは GTFS の識別子を返す**"
        "（`stops.txt` / `stop_name`）。日本語を英語 UI に混ぜるより読める"
    ),
)

ProfileParam = Query(
    default=None,
    description="gtfs_jp_4 / gtfs_jp_3 / international。既定はサーバ設定値",
)


def _profile_names() -> list[str]:
    return [name for name, _ in available_profiles()]


def _resolve_profile(profile: str | None) -> str:
    if profile is None:
        return get_settings().validation_profile
    if profile not in _profile_names():
        raise NotFoundError(
            f"プロファイルが見つかりません: {profile}",
            details={"profile": profile, "available": _profile_names()},
        )
    return profile


def _label(japanese: str, english: str | None, fallback: str, lang: str) -> str:
    """表示名。**英語の訳が無ければ GTFS の識別子を返す。**

    GTFS の識別子はもともと英語なので、訳の無い列に日本語を出すより
    `stop_name` と出したほうが英語の利用者には読める。
    """
    if lang != "en":
        return japanese
    return english or fallback


def _table_for_file(filename: str) -> str | None:
    """GTFS のファイル名 → DB テーブル名。

    **推測しない。** registry の各テーブルが持つ列定義（`FileSpec.filename`）を
    引き当てる。`stops.txt` → `stops` のように一致する組が多いが、
    `office_jp.txt` → `jp_offices` のように違う組もある。
    """
    for name in TABLES:
        info = get_table(name)
        if info is None:
            continue
        if info.virtual_spec is not None:
            if info.virtual_spec.filename == filename:
                return info.name
            continue
        for spec in (get_spec(profile) for profile in _profile_names()):
            file_spec = spec.get_file(filename)
            if file_spec is not None and file_spec.table == info.name:
                return info.name
    return None


def _column(spec: FieldSpec, lang: str, info: TableInfo | None = None) -> ColumnRead:
    references = spec.references
    reference_table = None

    # **参照先の表は registry が決める。**
    #
    # ファイル名からの推測（`.txt` を落とす）では当たらない組があり
    # （`office_jp.txt` は `jp_offices`）、ファイル名と実体が違う組もある
    # （`calendar_dates.service_id` は `calendar.txt` と書くが FK は services）。
    # DB の FK を持っているのは registry なので、そこを先に見る。
    if info is not None:
        for reference in info.references:
            if reference.field == spec.name:
                reference_table = reference.table
                break
        else:
            if info.parent_table and spec.model_attr == info.parent_attr:
                # **親そのものを指す ID 列**（`calendar.service_id` /
                # `shape_points.shape_id`）。FieldSpec の型は ID（参照ではなく
                # 「その表の ID」）だが、DB では親の FK として持つため、一覧 API は
                # `{pk, service_id}` に展開して返す。spec がそれを参照だと言わないと、
                # 画面は展開後の値を JSON のまま出す（「運行日 ID」の欄に
                # `{"pk":10,"service_id":"平日"}` と出ていた）
                reference_table = info.parent_table

    # registry に無い場合だけファイル名から引く
    if reference_table is None and references:
        reference_table = _table_for_file(references)

    # 画面は `references` の有無で「参照列か」を判断する。registry が参照だと
    # 言っているなら、ファイル名が無くても参照として扱わせる
    if references is None and reference_table is not None:
        references = reference_table

    # **既にある行では差し替えられない列。**
    #
    # `calendar` の pk は `service_pk` である（1 運行日に 1 行）。運行日 ID を
    # 別の値にする操作は「付け替え」ではなく「別の運行日の行を作って元を消す」
    # ことであり、サーバは拒否する（`_reject_key_change`）。**作成時は必要**
    # なので `editable` は落とさない — 更新のときだけ入力欄を出さない。
    key_locked = (
        info is not None
        and info.parent_attr is not None
        and info.pk_attr == info.parent_attr
        and spec.model_attr == info.parent_attr
    )

    return ColumnRead(
        name=spec.name,
        type=spec.type.value,
        requirement=spec.requirement.value,
        label=_label(spec.label, spec.label_en, spec.name, lang),
        description=spec.description,
        editable=spec.editable,
        key_locked=key_locked,
        sortable=spec.sortable,
        filterable=spec.filterable,
        filter_ops=allowed_op_names(spec),
        references=references,
        reference_table=reference_table,
        enum_values=[
            EnumValueRead(
                value=item.value,
                label=_label(item.label, item.label_en, str(item.value), lang),
            )
            for item in spec.enum_values
        ],
        min_value=spec.min_value,
        max_value=spec.max_value,
        max_length=spec.max_length,
        jp_extension=spec.jp_extension,
        suggestions=list(spec.suggestions),
        default_value=spec.default_value,
    )


def _table_spec(file_spec: FileSpec, lang: str = "ja") -> TableSpecRead | None:
    """FileSpec を応答へ。DB テーブルを持たない Tier D は返さない。"""
    if file_spec.table is None:
        return None

    info = get_table(file_spec.table)
    if info is None:
        return None

    # GTFS のファイルに対応しない内部テーブル（services / 設計書 D-7）は
    # `gtfs_file` を null にする。UI が「このファイルを Export する」と
    # 誤解しないようにするため。
    virtual = info.virtual_spec is file_spec

    return TableSpecRead(
        table=file_spec.table,
        gtfs_file=None if virtual else file_spec.filename,
        virtual=virtual,
        resource=info.resource,
        tier=file_spec.tier.value,
        file_requirement=file_spec.requirement.value,
        label=_label(file_spec.label, file_spec.label_en, file_spec.filename, lang),
        description=file_spec.description,
        # 画面のメニューで束ねる組（UI 設計 1-3）。表示名は画面側が持つ
        group=info.group,
        # **編集可否は Tier ではなく登録簿で決める。** 旧版 JP 拡張（Tier C）も
        # 列は spec で型付けされており、汎用の行編集がそのまま使える。旧版で
        # 出力する運用（`export_target_spec`）では手で作る必要があるし、
        # 取り込んだ行を直せないのも不便である（設計書 D-14 / API 設計 6-9）。
        # 編集を出さないテーブルは `row_editable=False` を registry に置く
        # （`shape_points` は専用画面で扱う。将来 Fares V2 を薄く格納する場合も同じ）。
        editable=info.row_editable,
        legacy_jp=file_spec.legacy_jp,
        single_row=info.single_row,
        menu_hidden=info.menu_hidden,
        primary_gtfs_id=file_spec.primary_gtfs_id,
        keyword_search_columns=list(file_spec.keyword_search_columns),
        display_column=info.display_attr,
        display_is_name=info.display_is_name,
        keyset_only=info.keyset_only,
        has_geometry=info.geometry_attr is not None,
        default_sort=list(info.default_sort),
        columns=[_column(field, lang, info) for field in file_spec.fields],
        reading_fields=[
            ReadingFieldRead(
                field=item.field,
                reading_requirement=item.reading_requirement.value,
                translation_requirement=item.translation_requirement.value,
            )
            for item in file_spec.reading_fields
        ],
    )


@router.get("/profiles", response_model=ProfileListResponse, summary="プロファイル一覧")
def list_profiles(auth: CurrentAuth) -> ProfileListResponse:
    profiles = [
        ProfileRead(name=name, label=label, file_count=len(get_spec(name).files))
        for name, label in available_profiles()
    ]

    return ProfileListResponse(profiles=profiles, default_profile=get_settings().validation_profile)


@router.get("/tables", response_model=TableSpecListResponse, summary="全テーブルの列定義")
def list_tables(
    auth: CurrentAuth, profile: str | None = ProfileParam, lang: str = LangParam
) -> TableSpecListResponse:
    resolved = _resolve_profile(profile)
    spec = get_spec(resolved)

    tables = [item for item in (_table_spec(file, lang) for file in spec.files) if item is not None]

    # GTFS ファイルを持たない内部テーブルも一覧に含める（UI の表選択に出す）
    covered = {item.table for item in tables}
    for info in TABLES.values():
        if info.virtual_spec is not None and info.name not in covered:
            virtual = _table_spec(info.virtual_spec, lang)
            if virtual is not None:
                tables.append(virtual)

    return TableSpecListResponse(profile=resolved, tables=tables)


@router.get(
    "/tables/{table}",
    response_model=TableSpecRead,
    summary="単一テーブルの列定義",
    description="汎用テーブル UI（列・フィルタ・編集フォーム）をこの定義から生成する。",
)
def get_table_spec(
    table: str,
    auth: CurrentAuth,
    profile: str | None = ProfileParam,
    lang: str = LangParam,
) -> TableSpecRead:
    resolved = _resolve_profile(profile)
    info = get_table(table)
    if info is None:
        raise NotFoundError(f"テーブルが見つかりません: {table}", details={"table": table})

    file_spec = get_spec(resolved).get_table(info.name) or info.virtual_spec
    if file_spec is None:
        raise NotFoundError(
            f"このプロファイルには存在しないテーブルです: {table}",
            details={"table": table, "profile": resolved},
        )

    result = _table_spec(file_spec, lang)
    if result is None:
        raise NotFoundError(f"テーブルが見つかりません: {table}", details={"table": table})
    return result
