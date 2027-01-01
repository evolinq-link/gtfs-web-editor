import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { useChangePassword } from "./useAuth";
import {
  validateNewPassword,
  validatePasswordConfirmation,
  validateRequired,
} from "./authValidation";

/** 自分のパスワード変更。他端末のセッションが切れることを事前に明示する。 */
export function PasswordPage() {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [touched, setTouched] = useState({
    current: false,
    password: false,
    confirmation: false,
  });

  const changePassword = useChangePassword();
  const toast = useToast();
  const navigate = useNavigate();

  const display = changePassword.error ? describeError(changePassword.error) : null;
  const fieldMessages = fieldErrorMap(changePassword.error);
  const currentError = validateRequired(currentPassword, "現在のパスワード");
  const passwordError = validateNewPassword(newPassword);
  const confirmationError = validatePasswordConfirmation(newPassword, confirmation);
  const blockedReason = currentError ?? passwordError ?? confirmationError;

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setTouched({ current: true, password: true, confirmation: true });
    if (blockedReason !== null) return;

    changePassword.mutate(
      { current_password: currentPassword, new_password: newPassword },
      {
        onSuccess: (result) => {
          toast.showSuccess(
            "パスワードを変更しました",
            result.revoked_sessions > 0
              ? `他の端末 ${result.revoked_sessions} 件のログインを解除しました。`
              : "",
          );
          void navigate("/", { replace: true });
        },
      },
    );
  };

  return (
    <div className="max-w-md">
      <h1 className="text-base font-semibold">パスワードを変更</h1>
      <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
        変更すると、この端末以外のログインはすべて解除されます。
      </p>

      <form
        onSubmit={handleSubmit}
        className="mt-4 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900"
        noValidate
      >
        <div className="flex flex-col gap-4">
          <div>
            <label htmlFor="current" className="block text-sm font-medium">
              現在のパスワード
            </label>
            <input
              id="current"
              type="password"
              autoComplete="current-password"
              required
              value={currentPassword}
              onChange={(event) => setCurrentPassword(event.target.value)}
              onBlur={() => setTouched((current) => ({ ...current, current: true }))}
              aria-invalid={touched.current && currentError !== null}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
            />
            {touched.current && currentError && (
              <p className="mt-1 text-xs text-red-700 dark:text-red-400">{currentError}</p>
            )}
          </div>

          <div>
            <label htmlFor="new" className="block text-sm font-medium">
              新しいパスワード
            </label>
            <input
              id="new"
              type="password"
              autoComplete="new-password"
              required
              value={newPassword}
              onChange={(event) => setNewPassword(event.target.value)}
              onBlur={() => setTouched((current) => ({ ...current, password: true }))}
              aria-invalid={
                (touched.password && passwordError !== null) ||
                fieldMessages.password !== undefined
              }
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
            />
            <p className="mt-1 text-xs text-slate-500">12 文字以上で設定してください。</p>
            {touched.password && passwordError && (
              <p className="mt-1 text-xs text-red-700 dark:text-red-400">{passwordError}</p>
            )}
            {fieldMessages.password && (
              <p className="mt-1 text-xs text-red-700 dark:text-red-400">
                {fieldMessages.password}
              </p>
            )}
          </div>

          <div>
            <label htmlFor="confirm" className="block text-sm font-medium">
              新しいパスワード（確認）
            </label>
            <input
              id="confirm"
              type="password"
              autoComplete="new-password"
              required
              value={confirmation}
              onChange={(event) => setConfirmation(event.target.value)}
              onBlur={() =>
                setTouched((current) => ({ ...current, confirmation: true }))
              }
              aria-invalid={touched.confirmation && confirmationError !== null}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
            />
            {touched.confirmation && confirmationError && (
              <p className="mt-1 text-xs text-red-700 dark:text-red-400">
                {confirmationError}
              </p>
            )}
          </div>

          {display && (
            <div
              role="alert"
              className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100"
            >
              <p className="font-medium">{display.title}</p>
              <p className="mt-0.5">{display.message}</p>
            </div>
          )}

          {blockedReason && !changePassword.isPending && (
            <p role="status" className="text-xs text-slate-500 dark:text-slate-400">
              {blockedReason}
            </p>
          )}

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => void navigate(-1)}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 dark:border-slate-600 dark:hover:bg-slate-800"
            >
              キャンセル
            </button>
            <button
              type="submit"
              disabled={changePassword.isPending || blockedReason !== null}
              className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
            >
              {changePassword.isPending ? "変更中…" : "変更する"}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}
