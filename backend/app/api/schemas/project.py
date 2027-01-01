"""Project のスキーマ。API 設計 4章。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ActorRef(BaseModel):
    """参照は展開したオブジェクトで返す（API 設計 6-1）。

    id だけを返すと一覧に名前を出せず N+1 リクエストになる。
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str


class ProjectPermissionFlags(BaseModel):
    """この Project の中で、応答を受け取ったユーザーが実際に何をできるか
    （複数事業者対応 / 設計書 E-11）。

    `GET /api/auth/me` が返すグローバルな `PermissionFlags` は Project 内
    ロール（owner/editor/viewer）を反映しない。システム管理者ではない
    Project メンバーはグローバル権限フラグが全て false になるため、フロント
    はこちらを見る（`ProjectRead`/`DatasetRead` に載る）。

    `MANAGE_USERS`/`MANAGE_PROJECTS`/`MANAGE_SETTINGS` はどの Project にも
    属さないので、ここには含めない（`GET /api/auth/me` のグローバルなフラグ
    のまま判定する）。
    """

    model_config = {"populate_by_name": True}

    manage_datasets: bool
    edit_gtfs: bool
    import_: bool = Field(alias="import")
    export: bool
    apply_diff: bool
    use_routing: bool
    manage_realtime: bool
    view_audit: bool


def no_project_permissions() -> ProjectPermissionFlags:
    return ProjectPermissionFlags(
        manage_datasets=False,
        edit_gtfs=False,
        import_=False,
        export=False,
        apply_diff=False,
        use_routing=False,
        manage_realtime=False,
        view_audit=False,
    )


ProjectPlan = Literal["free", "basic"]


class PlanFeatureFlags(BaseModel):
    """料金プラン(free/basic)によって、この Project で有効な機能。

    `ProjectPermissionFlags`（役割の軸）とは独立。役割が足りていても、
    プランが free だとここが false になりうる（逆もまた然り、役割が
    無ければプランに関係なくそもそも操作できない）。
    """

    route_shape: bool
    gis_analysis: bool


def no_plan_features() -> PlanFeatureFlags:
    return PlanFeatureFlags(route_shape=False, gis_analysis=False)


class ProjectRead(BaseModel):
    # `created_by` は DB では FK の整数列で、User オブジェクトは `creator`
    # リレーションから取る。読み込み元（creator）と出力名（created_by）が
    # 異なるため、validation_alias と serialization_alias を分けている。
    # これを揃えないと、整数を ActorRef として検証しようとして 500 になる。
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    name: str
    description: str | None
    plan: ProjectPlan
    created_by: ActorRef | None = Field(
        default=None, validation_alias="creator", serialization_alias="created_by"
    )
    created_at: datetime
    updated_at: datetime
    version: int
    # **既定値は「何もできない」側。** ルーターが必ず実際の値で上書きする
    # (`app/api/routers/projects.py`)。上書きし忘れても安全側に倒れるように、
    # 全許可ではなく全拒否をデフォルトにする。
    permissions: ProjectPermissionFlags = Field(default_factory=no_project_permissions)
    plan_features: PlanFeatureFlags = Field(default_factory=no_plan_features)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)


class ProjectUpdate(BaseModel):
    version: int = Field(description="楽観的ロック用。取得時の version を送る")
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)
    plan: ProjectPlan | None = Field(default=None, description="料金プラン。省略時は変更しない")


# -----------------------------------------------------------------------------
# 事業者情報（設計書 E-10 / API 設計 4-5）
# -----------------------------------------------------------------------------
class AgencyProfileRead(BaseModel):
    """**新規作成の初期値**であって、フィードの真実ではない。

    `configured` は「1 度でも保存したか」。画面はこれを見て「未設定です」を
    出す。全項目が空の profile 行と、行が無い状態を区別するために要る。
    """

    model_config = ConfigDict(from_attributes=True)

    project_id: int
    configured: bool = True

    agency_id: str | None = None
    agency_name: str | None = None
    agency_url: str | None = None
    agency_phone: str | None = None
    agency_email: str | None = None
    agency_fare_url: str | None = None

    publisher_name: str | None = None
    publisher_url: str | None = None

    official_name: str | None = None
    zip_number: str | None = None
    address: str | None = None
    president_pos: str | None = None
    president_name: str | None = None

    version: int = 0
    updated_at: datetime | None = None


class AgencyProfileWrite(BaseModel):
    """作成兼更新（`PUT`）。

    `version` は**既にある場合だけ**必須。1:0..1 なので「作成」と「更新」を
    利用者に選ばせる意味がない（親が決まっており ID を採番する余地もない）。
    """

    version: int | None = Field(
        default=None, description="既に保存されている場合は必須（楽観ロック）"
    )

    agency_id: str | None = Field(default=None, max_length=255)
    agency_name: str | None = Field(default=None, max_length=255)
    agency_url: str | None = Field(default=None, max_length=2_000)
    agency_phone: str | None = Field(default=None, max_length=100)
    agency_email: str | None = Field(default=None, max_length=255)
    agency_fare_url: str | None = Field(default=None, max_length=2_000)

    publisher_name: str | None = Field(default=None, max_length=255)
    publisher_url: str | None = Field(default=None, max_length=2_000)

    official_name: str | None = Field(default=None, max_length=255)
    zip_number: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=500)
    president_pos: str | None = Field(default=None, max_length=100)
    president_name: str | None = Field(default=None, max_length=100)
