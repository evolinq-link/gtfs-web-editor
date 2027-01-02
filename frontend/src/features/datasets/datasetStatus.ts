/**
 * Dataset の状態表示（UI 設計 5章）。
 *
 * **色とラベルを 1 箇所に置く。** 一覧・詳細・Project 詳細で別々に書くと、
 * 同じ状態が画面ごとに違う色で出て「別の意味」に見える。
 */

export const DATASET_STATUS_BADGES: Record<string, string> = {
  ready: "badge badge-success",
  validation_error: "badge badge-error",
  importing: "badge badge-info",
  import_failed: "badge badge-error",
  created: "badge badge-neutral",
  editing: "badge badge-info",
  archived: "badge badge-neutral",
};

export const DATASET_STATUS_LABELS: Record<string, string> = {
  ready: "利用可能",
  validation_error: "検証エラー",
  importing: "取り込み中",
  import_failed: "取り込み失敗",
  created: "未取り込み",
  editing: "編集中",
  archived: "アーカイブ",
};

/**
 * 改正サイクルの中での位置づけ（任意）。挙動には影響しない表示専用のラベル。
 * 同じ Project 内に複数 Dataset があるとき、どれが今の改正の前後かを
 * 一目で分けるためのもの（改正差分の比較先選びの手がかりにもなる）。
 */
export const REVISION_ROLE_LABELS: Record<string, string> = {
  current: "現行",
  pre_revision: "改正前",
  post_revision: "改正後",
};

export const REVISION_ROLE_BADGES: Record<string, string> = {
  current: "badge badge-success",
  pre_revision: "badge badge-neutral",
  post_revision: "badge badge-info",
};
