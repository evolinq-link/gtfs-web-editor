/**
 * Dataset の状態表示（UI 設計 5章）。
 *
 * **色とラベルを 1 箇所に置く。** 一覧・詳細・Project 詳細で別々に書くと、
 * 同じ状態が画面ごとに違う色で出て「別の意味」に見える。
 */

export const DATASET_STATUS_BADGES: Record<string, string> = {
  ready:
    "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  validation_error:
    "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
  importing: "bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-300",
  import_failed:
    "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300",
  created: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  editing:
    "bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-300",
  archived: "bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400",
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
  current:
    "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  pre_revision:
    "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  post_revision:
    "bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-300",
};
