import { useState } from "react";

import { useImeGuard } from "../lib/imeEnter";
import { useToast } from "./toastContext";

/**
 * 名前をその場で編集する共通コンポーネント（Project / Dataset の名前変更）。
 *
 * **権限が無い操作は消さずに無効化し、理由を出す**（`lib/permissionReason.ts`
 * と同じ方針）。鉛筆アイコンごと消すと「名前は変えられない」と誤解される。
 */
export function InlineRename({
  value,
  disabledReason,
  onSave,
  ariaLabel,
}: {
  value: string;
  /** `lib/permissionReason.ts::disabledReason()` の戻り値。`null` なら編集可能。 */
  disabledReason: string | null;
  onSave: (newValue: string) => Promise<unknown>;
  ariaLabel: string;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [pending, setPending] = useState(false);
  const toast = useToast();
  const ime = useImeGuard();

  if (!editing) {
    return (
      <span className="inline-flex items-center gap-1.5">
        {value}
        <button
          type="button"
          disabled={disabledReason !== null}
          onClick={() => {
            setDraft(value);
            setEditing(true);
          }}
          title={disabledReason ?? "名前を変更する"}
          aria-label={ariaLabel}
          className="text-sm text-slate-400 hover:text-slate-600 disabled:opacity-40 dark:hover:text-slate-300"
        >
          ✎
        </button>
      </span>
    );
  }

  const cancel = () => setEditing(false);

  const submit = () => {
    const trimmed = draft.trim();
    if (trimmed === "" || trimmed === value) {
      setEditing(false);
      return;
    }
    setPending(true);
    onSave(trimmed)
      .then(() => setEditing(false))
      .catch((error: unknown) => toast.showError(error))
      .finally(() => setPending(false));
  };

  return (
    <span className="inline-flex items-center gap-1">
      <input
        autoFocus
        value={draft}
        disabled={pending}
        onChange={(event) => setDraft(event.target.value)}
        onCompositionEnd={ime.onCompositionEnd}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            if (!ime.isCommitKey(event)) return;
            submit();
          }
          if (event.key === "Escape") cancel();
        }}
        aria-label={ariaLabel}
        className="rounded border border-slate-300 px-1.5 py-0.5 text-base font-semibold disabled:opacity-50 dark:border-slate-600 dark:bg-slate-950"
      />
      <button
        type="button"
        onClick={submit}
        disabled={pending}
        title="保存"
        aria-label="保存"
        className="text-emerald-600 disabled:opacity-40 dark:text-emerald-400"
      >
        ✓
      </button>
      <button
        type="button"
        onClick={cancel}
        disabled={pending}
        title="取消"
        aria-label="取消"
        className="text-slate-400 disabled:opacity-40 dark:text-slate-500"
      >
        ✕
      </button>
    </span>
  );
}

export default InlineRename;
