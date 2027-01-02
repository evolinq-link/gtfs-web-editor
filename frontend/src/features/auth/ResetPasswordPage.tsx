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
    <div className="auth-page flex min-h-screen items-center justify-center bg-[var(--ui-surface-subtle)] px-4">
      <PublicLanguagePicker />
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <h1 className="text-lg font-semibold tracking-tight">新しいパスワードを設定</h1>
        </div>

        <div className="auth-card rounded-2xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-5 bg-[var(--ui-surface)]">
          {token === "" ? (
            <div className="flex flex-col gap-4">
              <p className="text-sm text-[var(--state-error-text)]">
                リンクが不正です。メール内のリンクからもう一度お試しください。
              </p>
              <Link
                to="/forgot-password"
                className="text-center text-sm text-[var(--ui-accent)] underline"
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
                    className="mt-1 w-full rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm"
                  />
                  <p className="mt-1 text-xs text-[var(--ui-text-muted)]">12 文字以上で設定してください。</p>
                  {touched.password && passwordError && (
                    <p className="mt-1 text-xs text-[var(--state-error-text)]">{passwordError}</p>
                  )}
                  {fieldMessages.password && (
                    <p className="mt-1 text-xs text-[var(--state-error-text)]">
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
                    className="mt-1 w-full rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm"
                  />
                  {touched.confirmation && confirmationError && (
                    <p className="mt-1 text-xs text-[var(--state-error-text)]">
                      {confirmationError}
                    </p>
                  )}
                </div>

                {display && (
                  <div
                    role="alert"
                    className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-3 py-2 text-sm text-[var(--state-error-text)]"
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
                  className="rounded bg-[var(--ui-accent)] px-3 py-2 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
                >
                  {confirmReset.isPending ? "設定中…" : "パスワードを設定"}
                </button>

                {blockedReason && !confirmReset.isPending && (
                  <p role="status" className="text-xs text-[var(--ui-text-muted)]">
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
