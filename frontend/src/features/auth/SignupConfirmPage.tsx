import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { CompanyCredit } from "../../components/CompanyCredit";
import { PublicLanguagePicker } from "../../components/PublicLanguagePicker";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { useConfirmSignup } from "./useAuth";
import {
  validateNewPassword,
  validatePasswordConfirmation,
  validateRequired,
  validateUsername,
} from "./authValidation";
import { rememberLoginIdentifier } from "./rememberedIdentity";

/**
 * メール内のリンク（`?token=`）から来る、ユーザー名・組織名・パスワードの
 * 設定画面。組織名はそのまま新規 Project の名前になる（他の Project と
 * 同名でもよい。重複時は `signup_service` 側で自動的に連番を付ける）。
 *
 * `ResetPasswordPage` と同じ理由でログイン状態に関わらず到達できる
 * （`router.tsx` で認証ガードの外に置く）。成功すると、そのままアカウント
 * 作成 + 自動ログインまで完了するので（`useConfirmSignup`）、ログイン画面へは
 * 戻らずトップへ遷移する。
 */
export function SignupConfirmPage() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get("token") ?? "";

  const [username, setUsername] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [touched, setTouched] = useState({
    username: false,
    organization: false,
    password: false,
    confirmation: false,
  });

  const confirmSignup = useConfirmSignup();
  const navigate = useNavigate();

  const display = confirmSignup.error ? describeError(confirmSignup.error) : null;
  const fieldMessages = fieldErrorMap(confirmSignup.error);
  const usernameError = validateUsername(username);
  const organizationError = validateRequired(organizationName, "組織名");
  const passwordError = validateNewPassword(password);
  const confirmationError = validatePasswordConfirmation(password, confirmation);
  const blockedReason =
    usernameError ?? organizationError ?? passwordError ?? confirmationError;

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setTouched({
      username: true,
      organization: true,
      password: true,
      confirmation: true,
    });
    if (blockedReason !== null) return;
    rememberLoginIdentifier(username);
    confirmSignup.mutate(
      { token, username: username.trim(), password, organization_name: organizationName.trim() },
      {
        onSuccess: () => {
          void navigate("/", { replace: true });
        },
      },
    );
  };

  return (
    <div className="auth-page flex min-h-screen items-center justify-center bg-[var(--ui-surface-subtle)] px-4">
      <PublicLanguagePicker />
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <h1 className="text-lg font-semibold tracking-tight">登録の完了</h1>
        </div>

        <div className="auth-card rounded-2xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-5 bg-[var(--ui-surface)]">
          {token === "" ? (
            <div className="flex flex-col gap-4">
              <p className="text-sm text-[var(--state-error-text)]">
                リンクが不正です。メール内のリンクからもう一度お試しください。
              </p>
              <Link
                to="/signup"
                className="text-center text-sm text-[var(--ui-accent)] underline"
              >
                サインアップをやり直す
              </Link>
            </div>
          ) : (
            <form onSubmit={handleSubmit} noValidate>
              <div className="flex flex-col gap-4">
                <div>
                  <label htmlFor="username" className="block text-sm font-medium">
                    ユーザー名
                  </label>
                  <input
                    id="username"
                    type="text"
                    autoComplete="username"
                    required
                    autoFocus
                    value={username}
                    onChange={(event) => setUsername(event.target.value)}
                    onBlur={() => setTouched((current) => ({ ...current, username: true }))}
                    aria-invalid={
                      (touched.username && usernameError !== null) ||
                      fieldMessages.username !== undefined
                    }
                    className="mt-1 w-full rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm"
                  />
                  <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                    3文字以上64文字以内。半角英数字と . _ @ - が使えます。
                  </p>
                  {touched.username && usernameError && (
                    <p className="mt-1 text-xs text-[var(--state-error-text)]">{usernameError}</p>
                  )}
                  {fieldMessages.username && (
                    <p className="mt-1 text-xs text-[var(--state-error-text)]">
                      {fieldMessages.username}
                    </p>
                  )}
                </div>

                <div>
                  <label htmlFor="organization-name" className="block text-sm font-medium">
                    組織名
                  </label>
                  <input
                    id="organization-name"
                    type="text"
                    autoComplete="organization"
                    required
                    value={organizationName}
                    onChange={(event) => setOrganizationName(event.target.value)}
                    onBlur={() =>
                      setTouched((current) => ({ ...current, organization: true }))
                    }
                    aria-invalid={
                      (touched.organization && organizationError !== null) ||
                      fieldMessages.organization_name !== undefined
                    }
                    className="mt-1 w-full rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm"
                  />
                  <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                    他の利用者と同じ名前でも構いません。
                  </p>
                  {touched.organization && organizationError && (
                    <p className="mt-1 text-xs text-[var(--state-error-text)]">
                      {organizationError}
                    </p>
                  )}
                  {fieldMessages.organization_name && (
                    <p className="mt-1 text-xs text-[var(--state-error-text)]">
                      {fieldMessages.organization_name}
                    </p>
                  )}
                </div>

                <div>
                  <label htmlFor="new" className="block text-sm font-medium">
                    パスワード
                  </label>
                  <input
                    id="new"
                    type="password"
                    autoComplete="new-password"
                    required
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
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
                    パスワード（確認）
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
                  disabled={confirmSignup.isPending || blockedReason !== null}
                  className="rounded bg-[var(--ui-accent)] px-3 py-2 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
                >
                  {confirmSignup.isPending ? "登録中…" : "登録を完了する"}
                </button>

                {blockedReason && !confirmSignup.isPending && (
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
