import { ApiError, NetworkError } from "../api/client";
import type { FieldError, ReferenceDetails, VersionConflictDetails } from "../api/types";

/**
 * エラーコード → 表示方法の対応（UI 設計 1-10）。
 *
 * **画面ごとにエラー表示のロジックを書かない。** 40 個近いエラーコードの
 * 扱いが画面ごとにずれると、同じ状況で違う見え方になる。ここを唯一の
 * 対応表とする。
 *
 * 対応表に無いコードは定型メッセージへフォールバックする。サーバ側で
 * 新しいコードが追加されても画面が壊れない。
 */

/** どう見せるか。 */
export type Presentation =
  /** 画面上部のトースト（一時的） */
  | "toast"
  /** 対象フィールドへのインライン表示 */
  | "inline"
  /** 専用ダイアログ（衝突・参照など） */
  | "dialog"
  /** 画面内のバナー（状態による操作不可） */
  | "banner"
  /** 画面全体の空状態 */
  | "empty"
  /** 表示せず、呼び出し側が処理する（リダイレクト等） */
  | "handled";

export type Severity = "error" | "warning" | "info";

export interface ErrorDisplay {
  presentation: Presentation;
  severity: Severity;
  title: string;
  message: string;
  /** ユーザーが次に取るべき行動。null なら提示しない。 */
  hint: string | null;
  /** ログ突合用。管理者への問い合わせ時に伝える値。 */
  requestId: string | undefined;
  code: string;
}

interface Rule {
  presentation: Presentation;
  severity?: Severity;
  title: string;
  hint?: string;
}

const RULES: Record<string, Rule> = {
  // --- 認証・認可 -----------------------------------------------------------
  UNAUTHENTICATED: {
    presentation: "handled",
    title: "ログインが必要です",
  },
  INVALID_CREDENTIALS: {
    presentation: "inline",
    title: "ログインできません",
    hint: "ユーザー名とパスワードを確認してください。",
  },
  ACCOUNT_LOCKED: {
    presentation: "inline",
    title: "アカウントがロックされています",
    hint: "しばらく待ってから再試行するか、管理者にロック解除を依頼してください。",
  },
  ACCOUNT_INACTIVE: {
    presentation: "inline",
    title: "アカウントが無効です",
    hint: "管理者に有効化を依頼してください。",
  },
  FORBIDDEN: {
    presentation: "toast",
    title: "権限がありません",
    hint: "この操作には別の権限が必要です。管理者に確認してください。",
  },
  CSRF_FAILED: {
    presentation: "toast",
    title: "リクエストの検証に失敗しました",
    hint: "ページを再読み込みしてから、もう一度操作してください。",
  },
  MAIL_NOT_CONFIGURED: {
    presentation: "inline",
    title: "この機能は現在利用できません",
    hint: "しばらくしてから再試行するか、管理者に問い合わせてください。",
  },
  INVALID_MFA_CODE: {
    presentation: "inline",
    title: "コードが正しくありません",
    hint: "認証アプリの最新のコードか、未使用の復旧コードを入力してください。",
  },
  MFA_CHALLENGE_INVALID: {
    presentation: "inline",
    title: "セッションの有効期限が切れました",
    hint: "もう一度ユーザー名とパスワードからログインしてください。",
  },
  MFA_ALREADY_ENABLED: {
    presentation: "toast",
    title: "既にMFAが有効です",
  },
  MFA_SETUP_NOT_STARTED: {
    presentation: "toast",
    title: "先にMFAの設定を開始してください",
  },

  // --- 対象・状態 -----------------------------------------------------------
  NOT_FOUND: {
    presentation: "empty",
    title: "見つかりません",
    hint: "削除された可能性があります。一覧に戻って確認してください。",
  },
  VERSION_CONFLICT: {
    presentation: "dialog",
    // 版数のずれは別タブ・別画面での自分自身の操作でも起きるため、
    // 「他のユーザー」と決めつけない（RowEditDialogs.tsx のダイアログと同じ理由）。
    title: "読み込み時から内容が変わっています",
    hint: "最新の内容を確認してから、上書きするか自分の変更を破棄するか選んでください。",
  },
  REFERENCED: {
    presentation: "dialog",
    title: "他のデータから参照されています",
    hint: "参照している側を先に修正するか、一緒に削除する対象を選んでください。",
  },
  DUPLICATE_PROJECT_NAME: {
    presentation: "inline",
    title: "同じ名前があります",
    hint: "別の名前を入力してください。",
  },
  DUPLICATE_USERNAME: {
    presentation: "inline",
    title: "このユーザー名は使われています",
    hint: "別のユーザー名を入力してください。",
  },
  DUPLICATE_EMAIL: {
    presentation: "inline",
    title: "このメールアドレスは使われています",
    hint: "別のメールアドレスを入力してください。",
  },
  DUPLICATE_GTFS_ID: {
    presentation: "inline",
    title: "この ID は既に存在します",
    hint: "GTFS の ID は Dataset 内で一意である必要があります。",
  },
  // 親 1 件につき 1 行のテーブル（agency_jp / routes_jp）の二重作成
  ROW_EXISTS: {
    presentation: "inline",
    title: "その行は既にあります",
    hint: "追加ではなく、既にある行を編集してください。",
  },
  DATASET_BUSY: {
    presentation: "banner",
    severity: "warning",
    title: "取り込み処理中です",
    hint: "処理が完了するまで編集できません。",
  },
  DATASET_READONLY: {
    presentation: "banner",
    severity: "warning",
    title: "読み取り専用です",
    hint: "編集するには読み取り専用の設定を解除してください。",
  },
  DATASET_ARCHIVED: {
    presentation: "banner",
    severity: "warning",
    title: "アーカイブ済みです",
    hint: "編集するには Dataset を復帰させてください。",
  },
  JOB_ALREADY_RUNNING: {
    presentation: "toast",
    severity: "warning",
    title: "処理が実行中です",
    hint: "完了を待ってから再度実行してください。",
  },

  // --- 入力 -----------------------------------------------------------------
  VALIDATION_ERROR: {
    presentation: "inline",
    title: "入力内容を確認してください",
  },
  INVALID_SORT_FIELD: {
    presentation: "toast",
    title: "並び替えできない項目です",
  },
  INVALID_FILTER: {
    presentation: "toast",
    title: "指定できない絞り込みです",
  },
  INVALID_PAGINATION: {
    presentation: "toast",
    title: "ページ指定が不正です",
  },

  // --- 制限 -----------------------------------------------------------------
  RATE_LIMITED: {
    presentation: "toast",
    severity: "warning",
    title: "リクエストが多すぎます",
    hint: "しばらく待ってから再試行してください。",
  },
  UPLOAD_TOO_LARGE: {
    presentation: "inline",
    title: "ファイルが大きすぎます",
  },

  // --- サーバ側 -------------------------------------------------------------
  INTERNAL_ERROR: {
    presentation: "toast",
    title: "サーバエラーが発生しました",
    hint: "時間をおいて再試行してください。続く場合は管理者にリクエスト ID を伝えてください。",
  },
  EXTERNAL_SERVICE_ERROR: {
    presentation: "toast",
    title: "外部サービスに接続できません",
    hint: "時間をおいて再試行してください。",
  },
};

const FALLBACK: Rule = {
  presentation: "toast",
  title: "エラーが発生しました",
  hint: "続く場合は管理者にリクエスト ID を伝えてください。",
};

/** 例外を表示情報へ変換する。 */
export function describeError(error: unknown): ErrorDisplay {
  if (error instanceof NetworkError) {
    return {
      presentation: "toast",
      severity: "error",
      title: "接続できません",
      message: error.message,
      hint: "ネットワークとサーバの状態を確認してください。",
      requestId: undefined,
      code: "NETWORK_ERROR",
    };
  }

  if (ApiError.is(error)) {
    const rule = RULES[error.code] ?? FALLBACK;
    return {
      presentation: rule.presentation,
      severity: rule.severity ?? "error",
      title: rule.title,
      message: error.message,
      hint: rule.hint ?? null,
      requestId: error.requestId,
      code: error.code,
    };
  }

  return {
    presentation: "toast",
    severity: "error",
    title: "予期しないエラーが発生しました",
    message: error instanceof Error ? error.message : String(error),
    hint: null,
    requestId: undefined,
    code: "UNKNOWN_ERROR",
  };
}

// -----------------------------------------------------------------------------
// details の型付きアクセサ
//
// `details` の形はコードごとに決まっている（API 設計 1-12）。
// 呼び出し側でキャストを散らかさないよう、ここで型を確定させる。
// -----------------------------------------------------------------------------

export function fieldErrors(error: unknown): FieldError[] {
  if (!ApiError.is(error)) return [];
  if (!Array.isArray(error.details)) return [];
  return error.details.filter(
    (item): item is FieldError =>
      typeof item === "object" && item !== null && "field" in item && "message" in item,
  );
}

/**
 * フィールド名 → メッセージ。フォームのインライン表示に使う。
 *
 * サーバは 2 つの形で列の問題を返す。**どちらも入力欄へ返す。**
 *
 *   1. `details: [{field, message}, …]` … 値の形式が不正（Pydantic）
 *   2. `details: {missing_columns: […]}` … 必須の列が無い（行の作成）
 *
 * 2 を拾わないと、行の作成で「必須の列が指定されていません: agency_lang」が
 * トーストにだけ出て、**どの入力欄が空なのか分からない**。
 */
export function fieldErrorMap(error: unknown): Record<string, string> {
  const map: Record<string, string> = {};
  for (const item of fieldErrors(error)) {
    map[item.field] ??= item.message;
  }

  if (ApiError.is(error) && !Array.isArray(error.details) && typeof error.details === "object") {
    const details = error.details as {
      missing_columns?: unknown;
      field?: unknown;
      column?: unknown;
    };
    if (Array.isArray(details.missing_columns)) {
      for (const name of details.missing_columns) {
        if (typeof name === "string") map[name] ??= "必須です";
      }
    }
    // 単一列の指摘（`{field: "departure_time", …}`）も拾う
    if (typeof details.field === "string") {
      map[details.field] ??= describeError(error).message;
    }
    // **ID の重複も入力欄へ返す。** `DUPLICATE_GTFS_ID` は `column` で列を
    // 示す（`{table, column, value}`）。トーストだけだと消えたあとに
    // 「どの欄が悪いのか」が画面に残らない
    if (typeof details.column === "string") {
      map[details.column] ??= describeError(error).message;
    }
  }

  return map;
}

export function versionConflict<T>(error: unknown): VersionConflictDetails<T> | null {
  if (!ApiError.is(error) || error.code !== "VERSION_CONFLICT") return null;
  const details = error.details;
  if (typeof details !== "object" || details === null) return null;
  return details as VersionConflictDetails<T>;
}

export function referenceDetails(error: unknown): ReferenceDetails | null {
  if (!ApiError.is(error) || error.code !== "REFERENCED") return null;
  const details = error.details;
  if (typeof details !== "object" || details === null) return null;
  return details as ReferenceDetails;
}
