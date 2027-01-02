import { useState } from "react";

import { useImeGuard } from "../lib/imeEnter";
import { Icon } from "./Icon";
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
          className="p-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
        >
          <Icon name="edit" size={14} />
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
        className="rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-base font-semibold disabled:opacity-50"
      />
      <button
        type="button"
        onClick={submit}
        disabled={pending}
        title="保存"
        aria-label="保存"
        className="p-1 text-[var(--state-success-text)]"
      >
        <Icon name="check" size={14} />
      </button>
      <button
        type="button"
        onClick={cancel}
        disabled={pending}
        title="取消"
        aria-label="取消"
        className="p-1 text-[var(--ui-text-muted)]"
      >
        <Icon name="close" size={14} />
      </button>
    </span>
  );
}

export default InlineRename;
