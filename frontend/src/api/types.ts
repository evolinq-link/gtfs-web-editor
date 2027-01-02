/**
 * API の型定義。
 *
 * M4 以降は `openapi-typescript` で `schema.d.ts` を生成し、そこから型を導出する
 * （API 設計 13章）。M1 の時点でエンドポイントが 19 個しかないため、生成の
 * 仕組みを入れる前に手書きしている。生成へ切り替えるときは、この
 * ファイルの型を `schema.d.ts` からの派生に置き換えるだけで済むよう、
 * 名前を API のスキーマ名と一致させてある。
 */

/** 権限フラグ。Role 文字列ではなくこれで分岐する（UI 設計 1-5）。 */
export interface PermissionFlags {
  manage_users: boolean;
  manage_projects: boolean;
  manage_datasets: boolean;
  edit_gtfs: boolean;
  /** Python の予約語を避けるため wire 名は "import" */
  import: boolean;
  export: boolean;
  apply_diff: boolean;
  use_routing: boolean;
  manage_realtime: boolean;
  view_audit: boolean;
  manage_settings: boolean;
}

export type Permission = keyof PermissionFlags;

/**
 * この Project の中で、応答を受け取ったユーザーが実際に何をできるか
 * （複数事業者対応 / 設計書 E-11）。
 *
 * `PermissionFlags`（`GET /api/auth/me`）はグローバルな role しか見ておらず、
 * Project 内ロール（owner/editor/viewer）を反映しない。システム管理者では
 * ない Project メンバーは `PermissionFlags` がほぼ全て false になるため、
 * Dataset/Project 配下の画面の権限判定は必ずこちらを見る（`usePermission()`
 * ではなく、`project.permissions` / `dataset.permissions`）。
 *
 * `manage_users` / `manage_projects` / `manage_settings` はどの Project にも
 * 属さないので、ここには無い（引き続き `usePermission()` で判定する）。
 */
export interface ProjectPermissionFlags {
  manage_datasets: boolean;
  edit_gtfs: boolean;
  import: boolean;
  export: boolean;
  apply_diff: boolean;
  use_routing: boolean;
  manage_realtime: boolean;
  view_audit: boolean;
}

/**
 * 料金プラン(free/basic)によって、この Project で有効な機能。
 *
 * `ProjectPermissionFlags`（役割の軸）とは独立。役割が足りていても、
 * プランが free だとここが false になりうる。
 */
export interface PlanFeatureFlags {
  route_shape: boolean;
  gis_analysis: boolean;
}

export type ProjectPlan = "free" | "basic";

export type Role = "admin" | "editor" | "viewer";

export interface User {
  id: number;
  username: string;
  email: string;
  role: Role;
  is_active: boolean;
  /** システム管理者フラグ。Project の管理・メンバー管理・ユーザー管理に使う。
   * Project のデータ本体は、メンバーになっている Project のみアクセスできる */
  is_system_admin: boolean;
  /** MFA(TOTP)を有効化しているか。全員がオプションで有効化できる */
  mfa_enabled: boolean;
  last_login_at: string | null;
  created_at: string;
  updated_at: string;
  version: number;
  /**
   * 表示専用。role(グローバル)とは別に、自分の Project では owner ということ
   * がある（オンラインサインアップの既定）。ユーザー一覧（管理画面）だけが
   * 埋める — ログイン応答等では常に false
   */
  is_project_owner?: boolean;
  /**
   * 経路探索エンジン(GraphHopper)の API キーを登録済みか。**キー自体は
   * 含まれない**（書き込み専用。パスワードと同じ扱い）。
   */
  routing_api_key_configured: boolean;
}

export interface ActorRef {
  id: number;
  username: string;
}

export interface Project {
  id: number;
  name: string;
  description: string | null;
  plan: ProjectPlan;
  created_by: ActorRef | null;
  created_at: string;
  updated_at: string;
  version: number;
  permissions: ProjectPermissionFlags;
  plan_features: PlanFeatureFlags;
}

/**
 * 一覧応答（API 設計 1-6）。
 *
 * `total` が null になりうるのは契約である。大規模テーブルへ絞り込みをかけた
 * 場合、正確な件数を実用的な時間で数えられない。null のときは
 * ページ番号ジャンプを出さず「次へ / 前へ」に切り替える。
 */
export interface Page<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number | null;
  has_more: boolean;
}

/** ログイン成功。MFAが無効なユーザー、またはMFAコード検証後の最終応答。 */
export interface LoginSuccess {
  mfa_required: false;
  user: User;
  csrf_token: string;
}

/** パスワードは合っていたが、MFAコードの入力が必要。セッションはまだ無い。 */
export interface MfaChallenge {
  mfa_required: true;
  challenge_token: string;
  /** 「この端末を記憶する」で MFA を省略できる日数（サーバの設定値）。 */
  trust_device_days?: number | null;
}

export type LoginResponse = LoginSuccess | MfaChallenge;

export interface MeResponse {
  user: User;
  permissions: PermissionFlags;
  /** 管理者・編集者が MFA 未設定のとき true。フロントは /account/mfa へ誘導する。 */
  mfa_enrollment_required: boolean;
}

/** 統一エラー応答（要件38 / API 設計 1-12）。 */
export interface ApiErrorBody {
  code: string;
  message: string;
  details?: unknown;
  request_id?: string | null;
}

export interface ApiErrorEnvelope {
  error: ApiErrorBody;
}

/** 409 VERSION_CONFLICT の details（API 設計 1-7）。 */
export interface VersionConflictDetails<T = unknown> {
  expected_version: number;
  current_version: number;
  current?: T;
}

/** 409 REFERENCED の details（API 設計 1-8）。 */
export interface ReferenceDetails {
  deletable: boolean;
  references: {
    table: string;
    count: number;
    cascade_allowed: boolean;
  }[];
}

/** 422 VALIDATION_ERROR の details。 */
export interface FieldError {
  field: string;
  code: string;
  message: string;
}

// =============================================================================
// M4: Dataset と GTFS テーブル
// =============================================================================

export type DatasetStatus =
  | "created"
  | "importing"
  | "ready"
  | "validation_error"
  | "editing"
  | "archived"
  | "import_failed";

export type GtfsJpVersion =
  "jp_1" | "jp_2" | "jp_3" | "jp_4" | "international" | "unknown";
export type ValidationProfile = "gtfs_jp_4" | "gtfs_jp_3" | "international";
export type ExportTargetSpec = "gtfs_jp_4" | "gtfs_jp_3" | "as_imported" | "international";
/** 現行 / 改正前 / 改正後（任意。挙動には影響しない表示専用のラベル）。 */
export type RevisionRole = "current" | "pre_revision" | "post_revision";

export interface ProjectRef {
  id: number;
  name: string;
}

export interface Dataset {
  id: number;
  project: ProjectRef | null;
  name: string;
  description: string | null;
  status: DatasetStatus;
  source_type: string;
  source_url: string | null;
  /** `gtfs_data_jp:org/feed`。リポジトリから取り込んだ場合のみ入る。 */
  source_repository_id: string | null;
  revision_role: RevisionRole | null;
  imported_at: string | null;
  feed_start_date: string | null;
  feed_end_date: string | null;
  gtfs_jp_version: GtfsJpVersion | null;
  validation_profile: ValidationProfile | null;
  export_target_spec: ExportTargetSpec | null;
  /**
   * GTFS-JP 4.0 では「本仕様では表現できない複雑な運賃のみ」の場合に
   * `fare_attributes.txt` を省略できる。その申告。
   */
  fare_attributes_exempt: boolean;
  original_filename: string | null;
  original_file_size: number | null;
  has_passthrough_extensions: boolean;
  is_readonly: boolean;
  /** テーブル別の行数キャッシュ（設計書 E-3）。一覧の件数表示に使う。 */
  row_counts: Record<string, number>;
  created_by: ActorRef | null;
  created_at: string;
  updated_at: string;
  version: number;
  /** 所属 Project の実効権限（複数事業者対応 / 設計書 E-11）。 */
  permissions: ProjectPermissionFlags;
  /** 所属 Project の料金プランで有効な機能(役割とは独立の軸)。 */
  plan_features: PlanFeatureFlags;
}

export interface ValidationSummary {
  latest_run_id: number | null;
  profile: string | null;
  finished_at: string | null;
  error_count: number;
  warning_count: number;
  info_count: number;
  /** 指摘が上限で打ち切られたか。件数が実際より少ないことを示す。 */
  truncated: boolean;
}

export interface DatasetSummary {
  dataset: Dataset;
  row_counts: Record<string, number>;
  validation: ValidationSummary;
  /** 原本 ZIP が保持されているか。false だと Tier D を Export できない。 */
  original_available: boolean;
  running_jobs: Job[];
}

export interface DatasetFile {
  filename: string;
  present: boolean;
  recognized: boolean;
  header_columns: string[];
  unknown_columns: string[];
  row_count: number | null;
  byte_size: number | null;
  encoding: string | null;
  newline: string | null;
}

export interface Job {
  id: number;
  type: string;
  status: string;
  cancel_requested: boolean;
  dataset_id: number | null;
  project_id: number | null;
  params: Record<string, unknown>;
  progress: number;
  step: string | null;
  result: Record<string, unknown> | null;
  error_code: string | null;
  error_message: string | null;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface ValidationRun {
  id: number;
  dataset_id: number;
  trigger: string;
  profile: string;
  validator_version: string;
  external_validator: string | null;
  started_at: string;
  finished_at: string | null;
  error_count: number;
  warning_count: number;
  info_count: number;
  truncated_codes: { code: string; stored: number; total: number }[];
}

export interface ValidationRunDetail extends ValidationRun {
  /** code ごとの件数。既定でこの粒度で見せる（UI 設計 11章）。 */
  by_code: { code: string; severity: string; count: number }[];
}

/** 品質チェックで選べる GTFS 規格（`GET /api/spec/profiles`）。 */
export interface ValidationProfileOption {
  name: ValidationProfile;
  label: string;
  file_count: number;
}

export interface ValidationProfileList {
  profiles: ValidationProfileOption[];
  default_profile: string;
}

export interface ValidationIssue {
  id: number;
  severity: "ERROR" | "WARNING" | "INFO";
  code: string;
  message: string;
  entity_table: string | null;
  entity_pk: number | null;
  entity_gtfs_id: string | null;
  filename: string | null;
  line_number: number | null;
  column_name: string | null;
  context: Record<string, unknown>;
  /** 該当行へ遷移するための API パス（要件42）。 */
  link: { resource: string } | null;
}

// -----------------------------------------------------------------------------
// 仕様メタデータ（API 設計 6-10）。汎用テーブル UI をこれで駆動する。
// -----------------------------------------------------------------------------
export type FilterOp =
  | "eq"
  | "ne"
  | "lt"
  | "lte"
  | "gt"
  | "gte"
  | "contains"
  | "starts"
  | "ends"
  | "in"
  | "between"
  | "isnull";

export interface EnumValue {
  value: number | string;
  label: string;
}

export interface ColumnSpec {
  name: string;
  type: string;
  /** 必須区分。**プロファイル依存なのでサーバの値に従う**（設計書 A-5-5）。 */
  requirement: string;
  label: string;
  description: string;
  editable: boolean;
  /**
   * 既にある行では差し替えられない列（`calendar.service_id`）。
   *
   * **作成時は指定が必要**なので `editable` は true のまま。更新のときだけ
   * 入力欄を出さない（サーバは差し替えを拒否する）。
   */
  key_locked: boolean;
  sortable: boolean;
  filterable: boolean;
  filter_ops: FilterOp[];
  references: string | null;
  reference_table: string | null;
  enum_values: EnumValue[];
  min_value: number | null;
  max_value: number | null;
  max_length: number | null;
  jp_extension: boolean;
  /** 入力の候補。**値は制限されない**（enum_values との違い）。 */
  suggestions: string[];
  /** 新規作成時の初期値（agency_timezone なら Asia/Tokyo）。 */
  default_value: string | null;
}

export interface TableSpec {
  table: string;
  gtfs_file: string | null;
  /** GTFS ファイルに対応しない内部テーブル（services / shapes）。 */
  virtual: boolean;
  resource: string;
  /**
   * メニューで束ねる組（サーバの登録簿が持つ / UI 設計 1-3）。
   *
   * **画面にテーブル名の一覧を持たない。** 持つとテーブルが増えたときに
   * 直し忘れ、新しい表がメニューから消える。
   */
  group: string;
  tier: string;
  file_requirement: string;
  label: string;
  description: string;
  editable: boolean;
  /**
   * Dataset に 1 行しか持てない表（`feed_info`）。
   *
   * **表ではなく設定フォームで見せる。** 行の一覧＋「+ 新規」で見せると
   * 2 行目を作れてしまい、どちらが効くのかという問いを利用者に作らせる。
   */
  single_row: boolean;
  /**
   * GTFS-JP 旧版だけのファイル（agency_jp / office_jp / pattern_jp / routes_jp）。
   *
   * **編集はできるが、第4.0版の Export には出ない。** 出力の版は Dataset の
   * 設定（`export_target_spec`）で決まるので、画面はその関係を添える。
   */
  legacy_jp: boolean;
  /**
   * メニューに並べない表（`shape_points`）。
   *
   * 画面と API は残る。**`shapes` の行から 1 形状に絞って**開く。絞らずに
   * 開くと全形状の点が並ぶだけで意味を持たず、書くこともできない。
   */
  menu_hidden: boolean;
  primary_gtfs_id: string | null;
  keyword_search_columns: string[];
  /** 人が読む名前の列（stops なら stop_name）。参照を選ばせる UI で使う。 */
  display_column: string | null;
  /**
   * `display_column` がその行を言い表す名前か。
   *
   * false のときは GTFS ID を主に出す（`trips.trip_headsign` は行先の表示で
   * あって便の名前ではなく、同じ路線の全便が同じ値になる）。
   */
  display_is_name: boolean;
  /** true ならカーソルページング必須（stop_times / shape_points）。 */
  keyset_only: boolean;
  has_geometry: boolean;
  default_sort: string[];
  columns: ColumnSpec[];
  reading_fields: { field: string; reading_requirement: string }[];
}

export interface TableSpecList {
  profile: string;
  tables: TableSpec[];
}

/** 参照の展開形（API 設計 6-1）。表示名の列名はテーブルごとに違う。 */
export type ReferenceValue = { pk: number } & Record<string, unknown>;

/** GTFS テーブルの 1 行。列は spec で決まるため索引型で受ける。 */
export type TableRow = {
  pk: number;
  readings?: Record<string, Record<string, string>>;
  extra_fields?: Record<string, unknown>;
  version?: number;
} & Record<string, unknown>;

export interface TableListResponse {
  items: TableRow[];
  page: number;
  page_size: number;
  total: number | null;
  has_more: boolean;
  sort: string | null;
  /** キーセットページングの次カーソル。 */
  next_cursor: number | null;
}
