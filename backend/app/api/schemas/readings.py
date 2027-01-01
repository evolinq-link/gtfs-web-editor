"""読み仮名・翻訳のスキーマ（API 設計 6-7）。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.services.readings_service import METHOD_RECORD_ID, READING_LANGUAGE


class ReadingTargetRead(BaseModel):
    table: str
    field: str
    label: str
    requirement: str = Field(description="ja-Hrkt の要求度（必須 / 推奨）")
    severity_if_missing: str = Field(description="欠落したときの重大度（ERROR / WARNING）")
    missing_count: int | None = Field(
        default=None,
        description="この対象の欠落件数。一覧取得時に language を指定したときだけ入る",
    )


class ReadingTargetsResponse(BaseModel):
    targets: list[ReadingTargetRead]


class ReadingValue(BaseModel):
    text: str
    via: str = Field(
        description=(
            "どちらの方式で解決されたか。record_id / field_value。"
            "両方ある場合は record_id が優先される（設計書 A-5-4）"
        )
    )
    translation_pk: int


class ReadingItem(BaseModel):
    table: str
    record_pk: int
    record_id: str
    record_sub_id: str | None = None
    field: str
    value: str | None = Field(description="元の値（読みを付ける対象の文字列）")
    translations: dict[str, ReadingValue]


class ReadingListResponse(BaseModel):
    items: list[ReadingItem]


class MissingReadingItem(BaseModel):
    table: str
    field: str
    label: str
    record_pk: int
    record_id: str
    record_sub_id: str | None = None
    value: str | None
    severity: str


class MissingReadingsResponse(BaseModel):
    items: list[MissingReadingItem]
    total: int = Field(description="欠落している件数の合計（打ち切り前）")
    returned: int
    truncated: bool = Field(description="上限で打ち切ったか。true なら total > returned")
    by_severity: dict[str, int]
    language: str


class ReadingUpsertRequest(BaseModel):
    table: str = Field(description="対象テーブル（例: stops）")
    field: str = Field(description="対象列（例: stop_name）")
    record_pk: int
    language: str = READING_LANGUAGE
    text: str = Field(min_length=1, max_length=500)
    method: str = Field(
        default=METHOD_RECORD_ID,
        description=(
            "record_id（既定・その行だけ）または field_value（同じ表記すべて）。"
            "既定を record_id にしているのは、同名の停留所に別の読みを付けられるため"
        ),
    )


class ReadingUpsertResponse(BaseModel):
    table: str
    record_pk: int
    record_id: str
    field: str
    value: str | None
    language: str
    text: str
    via: str
    translation_pk: int
    severity_if_missing: str


class ReadingDeleteResponse(BaseModel):
    deleted: int


__all__ = [
    "MissingReadingItem",
    "MissingReadingsResponse",
    "ReadingDeleteResponse",
    "ReadingItem",
    "ReadingListResponse",
    "ReadingTargetRead",
    "ReadingTargetsResponse",
    "ReadingUpsertRequest",
    "ReadingUpsertResponse",
    "ReadingValue",
]
