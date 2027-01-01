import { useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import type ReCAPTCHA from "react-google-recaptcha";

import { CompanyCredit } from "../../components/CompanyCredit";
import { PublicLanguagePicker } from "../../components/PublicLanguagePicker";
import { Recaptcha } from "../../components/Recaptcha";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { recaptchaRequired } from "../../lib/recaptcha";
import { useRequestSignup } from "./useAuth";
import {
  emailRequestBlockedReason,
  looksLikeEmail,
  validateEmail,
} from "./authValidation";
import { readLastEmail, rememberEmail } from "./rememberedIdentity";

/**
 * オンラインサインアップの入口。`ForgotPasswordPage` と同じ未認証向けレイアウト。
 *
 * **アカウントの存在有無を画面から推測できないようにする。** サーバの応答は
 * 常に同一の文言なので、送信できた時点でその文言をそのまま出す
 * （新規登録/既存アカウントを分けて出さない）。
 */
export function SignupPage() {
  const location = useLocation();
  const carriedEmail = (location.state as { email?: string } | null)?.email?.trim() ?? "";
  const [email, setEmail] = useState(
    () => (looksLikeEmail(carriedEmail) ? carriedEmail : readLastEmail()),
  );
  const [sent, setSent] = useState(false);
  const [captchaToken, setCaptchaToken] = useState("");
  const [touched, setTouched] = useState(false);
  const recaptchaRef = useRef<ReCAPTCHA>(null);
  const requestSignup = useRequestSignup();

  const display = requestSignup.error ? describeError(requestSignup.error) : null;
  const fieldMessages = fieldErrorMap(requestSignup.error);
  const emailError = touched ? validateEmail(email) : null;
  const blockedReason = emailRequestBlockedReason({
    email,
    recaptchaRequired,
    captchaToken,
    actionLabel: "確認メールを送信",
  });

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setTouched(true);
    if (blockedReason !== null) return;
    rememberEmail(email);
    requestSignup.mutate(
      { email: email.trim(), recaptcha_token: captchaToken },
      {
        onSuccess: () => setSent(true),
        onError: () => {
          recaptchaRef.current?.reset();
          setCaptchaToken("");
        },
      },
    );
  };

  return (
    <div className="auth-page flex min-h-screen items-center justify-center bg-slate-50 px-4 dark:bg-slate-950">
      <PublicLanguagePicker />
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <h1 className="text-lg font-semibold tracking-tight">新規登録</h1>
        </div>

        <div className="auth-card rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          {sent ? (
            <div className="flex flex-col gap-4">
              <p className="text-sm text-slate-700 dark:text-slate-300">
                確認メールを送信しました。メール内のリンクから登録を完了してください。
              </p>
              <Link
                to="/login"
                state={{ email }}
                className="text-sm text-sky-700 underline dark:text-sky-400"
              >
                ログイン画面に戻る
              </Link>
            </div>
          ) : (
            <form onSubmit={handleSubmit} noValidate>
              <div className="flex flex-col gap-4">
                <p className="text-sm text-slate-600 dark:text-slate-400">
                  メールアドレスを入力してください。確認用のリンクを送信します。
                </p>

                <div>
                  <label htmlFor="email" className="block text-sm font-medium">
                    メールアドレス
                  </label>
                  <input
                    id="email"
                    name="email"
                    type="email"
                    autoComplete="email"
                    required
                    autoFocus
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                    onBlur={() => {
                      setTouched(true);
                      if (validateEmail(email) === null) rememberEmail(email);
                    }}
                    aria-invalid={emailError !== null || fieldMessages.email !== undefined}
                    className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm focus:border-sky-500 dark:border-slate-600 dark:bg-slate-950"
                  />
                  {emailError && (
                    <p className="mt-1 text-xs text-red-700 dark:text-red-400">{emailError}</p>
                  )}
                  {fieldMessages.email && (
                    <p className="mt-1 text-xs text-red-700 dark:text-red-400">
                      {fieldMessages.email}
                    </p>
                  )}
                </div>

                <Recaptcha ref={recaptchaRef} onChange={(token) => setCaptchaToken(token ?? "")} />

                {display && (
                  <div
                    role="alert"
                    className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100"
                  >
                    <p className="font-medium">{display.title}</p>
                    <p className="mt-0.5">{display.message}</p>
                    {display.hint && <p className="mt-1 text-xs opacity-80">{display.hint}</p>}
                  </div>
                )}

                <button
                  type="submit"
                  disabled={requestSignup.isPending || blockedReason !== null}
                  className="rounded bg-sky-600 px-3 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
                >
                  {requestSignup.isPending ? "送信中…" : "確認メールを送信"}
                </button>

                {blockedReason && !requestSignup.isPending && (
                  <p role="status" className="text-xs text-slate-500 dark:text-slate-400">
                    {blockedReason}
                  </p>
                )}

                <Link
                  to="/login"
                  state={{ email }}
                  className="text-center text-sm text-sky-700 underline dark:text-sky-400"
                >
                  ログイン画面に戻る
                </Link>
              </div>
            </form>
          )}
        </div>
      </div>
      <CompanyCredit placement="auth" />
    </div>
  );
}
