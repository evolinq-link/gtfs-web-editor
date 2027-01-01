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
    <div className="auth-page flex min-h-screen items-center justify-center bg-slate-50 px-4 dark:bg-slate-950">
      <PublicLanguagePicker />
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <h1 className="text-lg font-semibold tracking-tight">登録の完了</h1>
        </div>

        <div className="auth-card rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          {token === "" ? (
            <div className="flex flex-col gap-4">
              <p className="text-sm text-red-700 dark:text-red-400">
                リンクが不正です。メール内のリンクからもう一度お試しください。
              </p>
              <Link
                to="/signup"
                className="text-center text-sm text-sky-700 underline dark:text-sky-400"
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
                    className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
                  />
                  <p className="mt-1 text-xs text-slate-500">
                    3文字以上64文字以内。半角英数字と . _ @ - が使えます。
                  </p>
                  {touched.username && usernameError && (
                    <p className="mt-1 text-xs text-red-700 dark:text-red-400">{usernameError}</p>
                  )}
                  {fieldMessages.username && (
                    <p className="mt-1 text-xs text-red-700 dark:text-red-400">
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
                    className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
                  />
                  <p className="mt-1 text-xs text-slate-500">
                    他の利用者と同じ名前でも構いません。
                  </p>
                  {touched.organization && organizationError && (
                    <p className="mt-1 text-xs text-red-700 dark:text-red-400">
                      {organizationError}
                    </p>
                  )}
                  {fieldMessages.organization_name && (
                    <p className="mt-1 text-xs text-red-700 dark:text-red-400">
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
                  disabled={confirmSignup.isPending || blockedReason !== null}
                  className="rounded bg-sky-600 px-3 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
                >
                  {confirmSignup.isPending ? "登録中…" : "登録を完了する"}
                </button>

                {blockedReason && !confirmSignup.isPending && (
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
