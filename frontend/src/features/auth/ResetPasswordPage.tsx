import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { CompanyCredit } from "../../components/CompanyCredit";
import { PublicLanguagePicker } from "../../components/PublicLanguagePicker";
import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { useConfirmPasswordReset } from "./useAuth";
import {
  validateNewPassword,
  validatePasswordConfirmation,
} from "./authValidation";

/**
 * メール内のリンク（`?token=`）から来る、新パスワードの設定画面。
 *
 * ログイン状態に関わらず到達できる（`router.tsx` で認証ガードの外に置く）。
 * 別セッションで既にログイン中でも、このリンクからのリセットは完了できる
 * べきだから。
 */
export function ResetPasswordPage() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get("token") ?? "";

  const [newPassword, setNewPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [touched, setTouched] = useState({ password: false, confirmation: false });

  const confirmReset = useConfirmPasswordReset();
  const toast = useToast();
  const navigate = useNavigate();

  const display = confirmReset.error ? describeError(confirmReset.error) : null;
  const fieldMessages = fieldErrorMap(confirmReset.error);
  const passwordError = validateNewPassword(newPassword);
  const confirmationError = validatePasswordConfirmation(newPassword, confirmation);
  const blockedReason = passwordError ?? confirmationError;

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setTouched({ password: true, confirmation: true });
    if (blockedReason !== null) return;

    confirmReset.mutate(
      { token, new_password: newPassword },
      {
        onSuccess: (result) => {
          toast.showSuccess(
            "パスワードを再設定しました",
            result.revoked_sessions > 0 ? "既存のログインはすべて解除されました。" : "",
          );
          void navigate("/login", { replace: true });
        },
      },
    );
  };

  return (
    <div className="auth-page flex min-h-screen items-center justify-center bg-slate-50 px-4 dark:bg-slate-950">
      <PublicLanguagePicker />
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <h1 className="text-lg font-semibold tracking-tight">新しいパスワードを設定</h1>
        </div>

        <div className="auth-card rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          {token === "" ? (
            <div className="flex flex-col gap-4">
              <p className="text-sm text-red-700 dark:text-red-400">
                リンクが不正です。メール内のリンクからもう一度お試しください。
              </p>
              <Link
                to="/forgot-password"
                className="text-center text-sm text-sky-700 underline dark:text-sky-400"
              >
                パスワード再設定をやり直す
              </Link>
            </div>
          ) : (
            <form onSubmit={handleSubmit} noValidate>
              <div className="flex flex-col gap-4">
                <div>
                  <label htmlFor="new" className="block text-sm font-medium">
                    新しいパスワード
                  </label>
                  <input
                    id="new"
                    type="password"
                    autoComplete="new-password"
                    required
                    autoFocus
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
                    {display.hint && (
                      <p className="mt-1 text-xs opacity-80">{display.hint}</p>
                    )}
                  </div>
                )}

                <button
                  type="submit"
                  disabled={confirmReset.isPending || blockedReason !== null}
                  className="rounded bg-sky-600 px-3 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
                >
                  {confirmReset.isPending ? "設定中…" : "パスワードを設定"}
                </button>

                {blockedReason && !confirmReset.isPending && (
                  <p role="status" className="text-xs text-slate-500 dark:text-slate-400">
                    {blockedReason}
                  </p>
                )}
              </div>
            </form>
          )}
        </div>
      </div>
      <CompanyCredit placement="auth" />
    </div>
  );
}
