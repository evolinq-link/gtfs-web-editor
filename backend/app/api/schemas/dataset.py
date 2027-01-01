"""Dataset / Import / Job / Validation のスキーマ（API 設計 5章・8章）。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_serializer

from app.api.schemas.project import (
    ActorRef,
    PlanFeatureFlags,
    ProjectPermissionFlags,
    no_plan_features,
    no_project_permissions,
)
from app.gtfs.gtfs_time import format_date

DatasetStatus = Literal[
    "created", "importing", "ready", "validation_error", "editing", "archived", "import_failed"
]
GtfsJpVersion = Literal["jp_1", "jp_2", "jp_3", "jp_4", "international", "unknown"]
ValidationProfile = Literal["gtfs_jp_4", "gtfs_jp_3", "international"]
ExportTargetSpec = Literal["gtfs_jp_4", "gtfs_jp_3", "as_imported", "international"]
ExportComplianceStatus = Literal["compliant", "errors", "unverified", "not_applicable"]
# 現行 / 改正前 / 改正後（任意。挙動には影響しない表示専用のラベル）
RevisionRole = Literal["current", "pre_revision", "post_revision"]


class ProjectRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class DatasetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    project: ProjectRef | None = None
    name: str
    description: str | None
    status: DatasetStatus

    source_type: str
    copied_from_dataset_id: int | None = None
    source_url: str | None
    # どのリポジトリのどのフィードから取ったか（`gtfs_data_jp:org/feed`）。
    # 取り込み元をたどれるようにするため画面へ返す（要件40 の精神）
    source_repository_id: str | None = None
    revision_role: RevisionRole | None = None

    imported_at: datetime | None
    # **GTFS 由来の日付は GTFS 表記のまま返す**（API 設計 1-9）。
    # ISO 8601 へ変換すると表現が 4 箇所で違うことになる。
    feed_start_date: date | None
    feed_end_date: date | None

    gtfs_jp_version: GtfsJpVersion | None
    validation_profile: ValidationProfile | None
    export_target_spec: ExportTargetSpec | None
    fare_attributes_exempt: bool = Field(
        description="複雑な運賃のみのため GTFS-JP 4.0 で fare_attributes.txt を必須としない"
    )

    original_filename: str | None
    original_file_size: int | None
    has_passthrough_extensions: bool
    is_readonly: bool

    row_counts: dict[str, int]

    created_by: ActorRef | None = Field(
        default=None, validation_alias="creator", serialization_alias="created_by"
    )
    created_at: datetime
    updated_at: datetime
    version: int
    # 所属 Project の実効権限(複数事業者対応 / 設計書 E-11)。既定は全拒否
    # (`app/api/schemas/project.py::ProjectPermissionFlags` と同じ理由)。
    permissions: ProjectPermissionFlags = Field(default_factory=no_project_permissions)
    # 所属 Project の料金プランで有効な機能(役割とは独立の軸)。
    plan_features: PlanFeatureFlags = Field(default_factory=no_plan_features)

    @field_serializer("feed_start_date", "feed_end_date")
    def _serialize_gtfs_date(self, value: date | None) -> str | None:
        return format_date(value) if value else None


class DatasetCreate(BaseModel):
    project_id: int
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)
    revision_role: RevisionRole | None = Field(
        default=None, description="現行 / 改正前 / 改正後（任意）"
    )


class DatasetUpdate(BaseModel):
    version: int
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)
    is_readonly: bool | None = None
    revision_role: RevisionRole | None = None
    # **明示的に外すための別フラグ。** `revision_role: None` は「変更しない」と
    # 区別が付かない（他の Optional 列と同じ規則）ため、クリアだけ別に受ける
    clear_revision_role: bool = False


class DatasetSpecUpdate(BaseModel):
    version: int
    gtfs_jp_version: GtfsJpVersion | None = None
    validation_profile: ValidationProfile | None = None
    export_target_spec: ExportTargetSpec | None = None
    fare_attributes_exempt: bool | None = Field(
        default=None,
        description=(
            "GTFS-JP 4.0 で「本仕様では表現できない複雑な運賃のみ」に該当する場合 true。"
            "true のとき fare_attributes.txt が無くても MISSING_REQUIRED_FILE にしない"
        ),
    )


class DatasetSpecResponse(BaseModel):
    dataset: DatasetRead
    revalidation_recommended: bool = Field(
        description=(
            "プロファイルが変わった場合 true。**自動で再検証はしない**"
            "（数百万行の再検査になるため）。UI は再検証ボタンを出す。"
        )
    )


class DatasetFileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    filename: str
    present: bool
    recognized: bool
    header_columns: list[str]
    unknown_columns: list[str]
    row_count: int | None
    byte_size: int | None
    encoding: str | None
    newline: str | None


class ValidationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    latest_run_id: int | None = None
    profile: str | None = None
    finished_at: datetime | None = None
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    truncated: bool = False


class DatasetSummary(BaseModel):
    """Dataset Detail 画面が 1 リクエストで描けるようにする（API 設計 5-1）。"""

    dataset: DatasetRead
    row_counts: dict[str, int]
    validation: ValidationSummary
    # 原本 ZIP がまだあるか。無いと Tier D のファイルを Export できない
    original_available: bool
    running_jobs: list[JobRead]


# -----------------------------------------------------------------------------
class ImportUrlRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    replace: bool = True


FeedRid = Literal["prev_3", "prev_2", "prev_1", "current", "next_1", "next_2", "next_3", "next"]


class ImportRepositoryRequest(BaseModel):
    """リポジトリからの取り込み（API 設計 5-2）。

    **URL は受け取らない。** 画面から任意の URL を取り込み経路へ差し込ませない
    ため、サーバが `organization_id` / `feed_id` から解決する。
    """

    repository: str = Field(default="gtfs_data_jp", max_length=64)
    organization_id: str = Field(min_length=1, max_length=255)
    feed_id: str = Field(min_length=1, max_length=255)
    replace: bool = True
    revision_role: RevisionRole | None = Field(
        default=None,
        description="この取り込みで Dataset に付ける改正ロール（現行 / 改正前 / 改正後・任意）",
    )
    rid: FeedRid = Field(
        default="current",
        description=(
            "取得する版（gtfs-data.jp の rid）。current = 現在有効、もしくは"
            "直近過去。prev_1..3 = N 回前の版。next_1..3 = N 回先の予告版。"
            "current 以外はメタデータ（有効期間等）を伴わない"
        ),
    )


class ImportLimits(BaseModel):
    """取り込みの上限（UI 設計 13-1）。

    **画面に出すために返す。** 512MB を超える ZIP を投げてから 413 で
    弾かれるより、投げる前に「上限 512MB」と読めるほうがよい。
    値は環境変数で変わるので、フロントに定数を置かない。
    """

    max_upload_size: int = Field(description="アップロードできる ZIP の最大バイト数")
    max_extracted_size: int = Field(description="展開後の合計サイズの上限")
    max_entries: int = Field(description="ZIP 内のエントリ数の上限")
    max_compression_ratio: int = Field(description="圧縮比の上限（ZIP Bomb 対策）")
    download_timeout: int = Field(description="URL 取り込みのタイムアウト（秒）")


class JobAccepted(BaseModel):
    job_id: int
    type: str
    status: str


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    status: str
    cancel_requested: bool
    dataset_id: int | None
    project_id: int | None
    params: dict[str, Any]
    progress: int
    step: str | None
    result: dict[str, Any] | None
    error_code: str | None
    # **Stack Trace を含めない**（要件38）
    error_message: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ValidationRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_id: int
    trigger: str
    profile: str
    validator_version: str
    external_validator: str | None
    started_at: datetime
    finished_at: datetime | None
    error_count: int
    warning_count: int
    info_count: int
    # 保存上限に達した code。「214 件」が実は打ち切られていることを隠さない
    truncated_codes: list[dict[str, Any]]


class ValidationRunDetail(ValidationRunRead):
    by_code: list[dict[str, Any]]


class EntityLink(BaseModel):
    """Validation 一覧から該当エンティティへ遷移するための参照（要件42）。"""

    resource: str


class ValidationIssueRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    severity: str
    code: str
    message: str
    entity_table: str | None
    entity_pk: int | None
    entity_gtfs_id: str | None
    filename: str | None
    line_number: int | None
    column_name: str | None
    context: dict[str, Any]
    link: EntityLink | None = None


class ValidationRuleRead(BaseModel):
    code: str
    description: str


class RunValidationRequest(BaseModel):
    profile: ValidationProfile | None = None


class DatasetCopyRequest(BaseModel):
    """Dataset の複製（API 設計 5-6 / 設計書 E-11）。

    `depth` は**累積**にしている。任意の組み合わせを許すと参照切れの Dataset を
    作れてしまう（`trips` は `routes` と `services` を要求する）。
    """

    name: str = Field(min_length=1, max_length=255, description="新しい Dataset の名前")
    description: str | None = Field(default=None, max_length=10_000)
    depth: Literal["agency", "network", "all"] = Field(
        default="network",
        description=(
            "agency = 事業者情報だけ / network = + 停留所・路線 / all = + 便・時刻。"
            "既定は network（改正で停留所と路線はほとんど変わらないため）"
        ),
    )


class DatasetCopyResponse(BaseModel):
    dataset: DatasetRead
    source_dataset_id: int
    depth: str
    copied_rows: dict[str, int] = Field(description="複製した件数（テーブル別）")
    notes: list[str] = Field(
        default_factory=list, description="引き継がなかったもの（原本 ZIP・検査結果など）"
    )


# -----------------------------------------------------------------------------
# Export（API 設計 5-3 / 設計書 G-3）
# -----------------------------------------------------------------------------
class ExportRequest(BaseModel):
    target_spec: ExportTargetSpec | None = Field(
        default=None,
        description=(
            "出力する版。省略時は Dataset の設定、それも無ければ gtfs_jp_4。"
            "`international` は GTFS Schedule、`as_imported` は取り込み時の構成のまま出す。"
        ),
    )
    skip_validation: bool = Field(
        default=False, description="出力前の Validation を省く（大規模データの再出力用）"
    )
    ignore_errors: bool = Field(
        default=False,
        description=(
            "**admin のみ。** `export.block_on_error` を有効にした環境で、"
            "ERROR があっても出力する（API 設計 5-3）"
        ),
    )


class ExportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_id: int
    target_spec: str
    status: str
    filename: str
    byte_size: int | None
    sha256: str | None
    file_counts: dict[str, int] = Field(
        default_factory=dict, description="出力したファイルごとの行数"
    )
    passthrough_files: list[str] = Field(
        default_factory=list, description="原本 ZIP から写したファイル（Tier D）"
    )
    validation_run_id: int | None
    error_count: int = Field(
        description="出力時点の ERROR 件数。**0 でなくても出力する**（設計書 G-3）"
    )
    created_at: datetime
    created_by: int | None = None

    @computed_field(  # type: ignore[prop-decorator]
        description=(
            "出力先仕様に対する準拠状態。`compliant`: 検証済みで ERROR 0 かつ未検証ファイルなし / "
            "`errors`: 検証 ERROR あり / `unverified`: 検証省略・Tier D ファイル同梱などで未検証 / "
            "`not_applicable`: `as_imported`（準拠判定の対象外）"
        )
    )
    @property
    def compliance_status(self) -> ExportComplianceStatus:
        if self.status in ("running", "failed"):
            return "unverified"
        if self.validation_run_id is None:
            return "unverified"
        if self.error_count > 0:
            return "errors"
        if self.target_spec == "as_imported":
            return "not_applicable"
        if self.passthrough_files or self.target_spec not in (
            "gtfs_jp_4",
            "gtfs_jp_3",
            "international",
        ):
            return "unverified"
        return "compliant"

    @computed_field(  # type: ignore[prop-decorator]
        description='`compliance_status == "compliant"` のとき true'
    )
    @property
    def compliant(self) -> bool:
        return self.compliance_status == "compliant"
