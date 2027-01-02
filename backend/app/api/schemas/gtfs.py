"""GTFS テーブルの応答スキーマ（API 設計 6-1）。

**行の中身は `dict[str, Any]` で返す。** 19 テーブル × 170 列を Pydantic
モデルとして書き起こすと、`app/gtfs/spec` と二重管理になり必ず乖離する
（設計書 B-3 の「唯一の真実」に反する）。列の型と必須区分は
`/api/spec/tables/{table}` が返し、フロントはそれを見て表を組む。

そのぶん OpenAPI の型は緩くなる。代わりに `RowEnvelope` の**構造**
（`pk` / 参照の展開形 / `readings` / `extra_fields`）は固定し、
フロントが構造を仮定できるようにする。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TableListResponse(BaseModel):
    """一覧応答（API 設計 1-6）。"""

    items: list[dict[str, Any]] = Field(
        description=(
            "行の配列。列は spec の順。参照列は {pk, gtfs_id, 表示名} に展開され、"
            "未解決参照は raw_*_id に残る"
        )
    )
    page: int
    page_size: int
    total: int | None = Field(
        default=None,
        description=(
            "総件数。大規模テーブルへ絞り込みをかけた場合は null。"
            "null のときページ番号ジャンプは提供せず has_more で判断する"
        ),
    )
    has_more: bool
    sort: str | None = Field(default=None, description="実際に適用された並び順")
    next_cursor: int | None = Field(
        default=None,
        description="キーセットページングの次カーソル。次が無ければ null",
    )


class RowResponse(BaseModel):
    """単行応答。"""

    model_config = {"extra": "allow"}

    pk: int


class ReferenceCount(BaseModel):
    """被参照の集計（API 設計 1-8）。削除可否の判断に使う。"""

    table: str
    label: str
    column: str = Field(description="参照している列")
    count: int
    mode: str = Field(
        description=(
            "削除時の扱い。cascade=親に従属（DB が削除）/ detach=参照を外す / "
            "block=既定では削除を拒否"
        )
    )
    cascade_allowed: bool = Field(
        description="cascade で名指しすれば削除してよいか。false なら別の手段が必要"
    )
    downstream: dict[str, int] = Field(
        default_factory=dict,
        description=(
            "この参照先を消した場合に DB の CASCADE で一緒に消える子孫の件数"
            "（テーブル名 → 件数。例: trips を消すと stop_times も消える）"
        ),
    )


class ReferencesResponse(BaseModel):
    deletable: bool = Field(description="cascade を指定せずに削除できるか")
    total: int
    references: list[ReferenceCount]


class RowWrite(BaseModel):
    """行の作成・更新（API 設計 6-1）。

    **列は spec で決まるため固定のフィールドを持たない。** 受け付ける形は
    「spec の列名」「参照列は `<列名>_pk`」「`extra_fields`」で、検証は
    `app/gtfs/field_input.py` が spec と照合して行う。

    `version` は更新時に必須（楽観ロック / API 設計 1-7）。
    """

    model_config = {"extra": "allow"}

    version: int | None = Field(
        default=None,
        description="更新・削除では必須。表示時点の version を送る",
    )


class DeleteResponse(BaseModel):
    deleted: dict[str, Any] = Field(description="削除した行の内容（監査と取り消し判断のため）")
    cascaded: dict[str, int] = Field(
        default_factory=dict, description="連鎖して削除・参照解除した件数（テーブル別）"
    )
    trip_version: int | None = Field(
        default=None,
        description="stop_times を削除したときの、更新後の親 Trip の version",
    )


class StopsTableRequest(BaseModel):
    """停留所の表形式入力（画面の一括入力）。

    `rows` は停留所の列名と値の配列。新規入力や ID 指定では空欄を無視する。
    一覧から編集する行は `_pk` と `_version` を含め、明示した空欄は値を消去する。
    """

    rows: list[dict[str, Any]] = Field(
        default_factory=list,
        description="行の配列。列名は stops の GTFS 列名（stop_name など）",
    )


class NextIdResponse(BaseModel):
    """新規行の入力欄に置く初期値（`GET /new-row-defaults`）。

    **単一の値ではなく列名の辞書にする。** 停留所では親を選ぶと `stop_id` と
    `stop_code` の 2 つが決まり（`1_01` と `01`）、事業者情報からは 5 列以上が
    一度に決まる。空の辞書は「提案できない」を意味し、画面は欄を空のままにする。
    """

    table: str
    values: dict[str, str] = Field(
        default_factory=dict, description="列名 → 提案する値。提案できなければ空"
    )


__all__ = [
    "DeleteResponse",
    "NextIdResponse",
    "ReferenceCount",
    "ReferencesResponse",
    "RowResponse",
    "RowWrite",
    "StopsTableRequest",
    "TableListResponse",
]
