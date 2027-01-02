import { useEffect, useId, useRef } from "react";
import type { ReactNode } from "react";

/**
 * 確認ダイアログ（UI 設計 1-6）。
 *
 * 破壊的操作には必ず確認を挟む（要件42）。`<dialog>` を使うことで、
 * フォーカストラップと Esc での閉止をブラウザに任せられる。
 *
 * `requireAcknowledgement` は、他のデータへ波及する操作（Shape の上書き保存
 * など）でチェックボックスによる同意を求めるためのもので、M7 で使う。
 */

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  /** 本文。何が起こるかを具体的に書く。 */
  children: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  /** 確定ボタンを危険色にするか。 */
  destructive?: boolean;
  /** 確定ボタンを無効にする。行き止まりにしないため理由も併記する。 */
  disabledReason?: string | null;
  /** 確定・取消の前に並べる追加操作（「保存して移動」など）。 */
  footerActions?: ReactNode;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel = "実行",
  cancelLabel = "キャンセル",
  destructive = false,
  disabledReason = null,
  footerActions,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
      dialog.showModal();
      cancelRef.current?.focus();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    // Esc で閉じたときも onCancel を呼ぶ。閉じたのに親の state が
    // open のままだと、次に開けなくなる。
    const handleClose = () => {
      if (open) onCancel();
    };
    dialog.addEventListener("close", handleClose);
    return () => dialog.removeEventListener("close", handleClose);
  }, [open, onCancel]);

  return (
    <dialog
      ref={dialogRef}
      onCancel={(event) => {
        if (busy) event.preventDefault();
      }}
      className="m-auto w-[min(32rem,calc(100%_-_2rem))] rounded-lg border border-slate-200 bg-white p-0 text-slate-900 backdrop:bg-slate-900/40 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
      aria-labelledby={titleId}
    >
      <form
        method="dialog"
        onSubmit={(event) => {
          event.preventDefault();
        }}
      >
        <h2
          id={titleId}
          className="border-b border-slate-200 px-4 py-3 text-sm font-semibold dark:border-slate-700"
        >
          {title}
        </h2>

        <div className="px-4 py-3 text-sm">{children}</div>

        {disabledReason && (
          <p className="mx-4 mb-3 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
            {disabledReason}
          </p>
        )}

        <div className="flex flex-wrap justify-end gap-2 border-t border-slate-200 px-4 py-3 dark:border-slate-700">
          {footerActions}
          <button
            type="button"
            ref={cancelRef}
            onClick={onCancel}
            disabled={busy}
            className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:border-slate-600 dark:hover:bg-slate-800"
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={busy || disabledReason !== null}
            className={
              destructive
                ? "rounded bg-red-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-50"
                : "rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
            }
          >
            {busy ? "処理中…" : confirmLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
}
