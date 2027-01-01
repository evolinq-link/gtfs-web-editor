import { ApiError } from "../api/client";
import { describeError } from "../lib/errors";

/**
 * 取得に失敗したことを伝える表示。
 *
 * **0 件と失敗を同じ見た目にしない。** 地図で「点が無い」ことと「取得できて
 * いない」ことが区別できないと、「地図に無いから存在しない」という誤解に
 * つながる。この製品でいちばん避けたい種類の誤解である（UI 設計 7章）。
 *
 * 再試行の手段を必ず添える。行き止まりを作らないため。
 */
export function QueryError({
  message,
  error,
  onRetry,
  compact = false,
}: {
  /** 何の取得に失敗したか（「停留所を取得できませんでした。」）。 */
  message: string;
  error: unknown;
  onRetry?: () => void;
  /** 地図の上など、狭い場所に出すとき。 */
  compact?: boolean;
}) {
  const detail = ApiError.is(error) ? describeError(error).message : null;
  const requestId = ApiError.is(error) ? error.requestId : undefined;

  return (
    <div
      role="alert"
      className={`rounded border border-rose-300 bg-rose-50 text-rose-900 dark:border-rose-800 dark:bg-rose-950 dark:text-rose-100 ${
        compact ? "px-3 py-2 text-xs" : "p-3 text-sm"
      }`}
    >
      <p className="font-medium">{message}</p>
      {detail && <p className="mt-0.5">{detail}</p>}
      <div className="mt-1 flex flex-wrap items-center gap-2">
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="rounded border border-rose-400 px-2 py-0.5 text-xs hover:bg-rose-100 dark:border-rose-700 dark:hover:bg-rose-900"
          >
            再試行
          </button>
        )}
        {/* 問い合わせのときにログと突き合わせられるようにする（設計書 I-5） */}
        {requestId && (
          <span className="text-xs text-rose-700 dark:text-rose-300">
            Request ID: <code>{requestId}</code>
          </span>
        )}
      </div>
    </div>
  );
}
