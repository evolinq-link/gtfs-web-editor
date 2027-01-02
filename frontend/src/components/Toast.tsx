import { useCallback, useMemo, useState } from "react";
import type { ReactNode } from "react";

import { describeError } from "../lib/errors";
import { Icon } from "./Icon";
import { ToastContext } from "./toastContext";
import type { ToastApi, ToastSeverity } from "./toastContext";

/**
 * トースト通知。
 *
 * エラー表示の入口を 1 つに絞るための仕組みである。各画面が独自に
 * エラー文言を組み立てると、同じエラーコードが画面ごとに違う見え方になる。
 * `showError(err)` に例外を渡せば、`lib/errors.ts` の対応表に従って
 * 表示が決まる（UI 設計 1-10）。
 */

interface Toast {
  id: number;
  severity: ToastSeverity;
  title: string;
  message: string;
  hint: string | null;
  requestId: string | undefined;
}

let nextId = 1;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);

  const dismiss = useCallback((id: number) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  const push = useCallback(
    (toast: Omit<Toast, "id">) => {
      const id = nextId++;
      setToasts((current) => [...current, { ...toast, id }]);
      // エラーは自動で消さない。利用者が読み終える前に消えると、
      // request_id を管理者へ伝えられなくなる。
      if (toast.severity === "success" || toast.severity === "info") {
        window.setTimeout(() => dismiss(id), 4000);
      }
    },
    [dismiss],
  );

  const showError = useCallback(
    (error: unknown) => {
      const display = describeError(error);
      // 専用ダイアログやインライン表示で扱うものはトーストに出さない。
      // 二重に見せると利用者がどちらを操作すべきか分からなくなる。
      if (display.presentation !== "toast") return;

      push({
        severity: display.severity === "warning" ? "warning" : "error",
        title: display.title,
        message: display.message,
        hint: display.hint,
        requestId: display.requestId,
      });
    },
    [push],
  );

  const showSuccess = useCallback(
    (title: string, message = "") => {
      push({
        severity: "success",
        title,
        message,
        hint: null,
        requestId: undefined,
      });
    },
    [push],
  );

  const value = useMemo<ToastApi>(
    () => ({ showError, showSuccess, dismiss }),
    [showError, showSuccess, dismiss],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <ToastViewport toasts={toasts} onDismiss={dismiss} />
    </ToastContext.Provider>
  );
}

const SEVERITY_CLASSES: Record<ToastSeverity, string> = {
  error: "toast-error",
  warning: "toast-warning",
  success: "toast-success",
  info: "toast-info",
};

const SEVERITY_ICONS: Record<ToastSeverity, "alertCircle" | "alertTriangle" | "check" | "info"> = {
  error: "alertCircle",
  warning: "alertTriangle",
  success: "check",
  info: "info",
};

const SEVERITY_LABELS: Record<ToastSeverity, string> = {
  error: "エラー",
  warning: "警告",
  success: "完了",
  info: "お知らせ",
};

function ToastViewport({
  toasts,
  onDismiss,
}: {
  toasts: Toast[];
  onDismiss: (id: number) => void;
}) {
  if (toasts.length === 0) return null;

  return (
    <div className="toast-viewport" aria-live="polite" aria-atomic="false">
      {toasts.map((toast) => (
        <div
          key={toast.id}
          role={toast.severity === "error" ? "alert" : "status"}
          className={`toast-card ${SEVERITY_CLASSES[toast.severity]}`}
        >
          <div className="flex items-start gap-2.5">
            <Icon name={SEVERITY_ICONS[toast.severity]} size={16} className="mt-0.5" />
            <div className="min-w-0 flex-1">
              <p className="font-semibold">
                <span className="sr-only">{SEVERITY_LABELS[toast.severity]}: </span>
                {toast.title}
              </p>
              {toast.message && <p className="mt-0.5 break-words opacity-90">{toast.message}</p>}
              {toast.hint && <p className="mt-1 text-xs opacity-80">{toast.hint}</p>}
              {toast.requestId && (
                <p className="tabular mt-1 text-xs opacity-70">
                  リクエスト ID: {toast.requestId}
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => onDismiss(toast.id)}
              className="rounded p-0.5 opacity-70 hover:opacity-100"
              aria-label="閉じる"
            >
              <Icon name="close" size={14} />
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}
