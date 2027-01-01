import { useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import type ReCAPTCHA from "react-google-recaptcha";

import { CompanyCredit } from "../../components/CompanyCredit";
import { PublicLanguagePicker } from "../../components/PublicLanguagePicker";
import { Recaptcha } from "../../components/Recaptcha";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { recaptchaRequired } from "../../lib/recaptcha";
import { useLogin, useLoginMfa } from "./useAuth";
import {
  loginBlockedReason,
  validateMfaCode,
  validateRequired,
} from "./authValidation";
import { rememberEmail, rememberLoginIdentifier, readLastEmail, readLastLoginIdentifier } from "./rememberedIdentity";
import { rememberDeviceLabel } from "./rememberDevice";
import { PRODUCT_TITLE } from "../../lib/product";

/**
 * ログイン画面（S-01）。
 *
 * エラーはトーストではなくフォーム内に出す。ログインの失敗は「入力を直す」
 * 操作に直結するため、入力欄の近くに表示するのが適切である
 * （UI 設計 1-10 の inline）。
 *
 * MFAが有効なユーザーは、パスワード認証の後にコード入力の2段目が挟まる
 * （`challengeToken` が非nullの間はコード入力フォームを出す）。サーバは
 * TOTPコードと復旧コードのどちらでも受け付けるため、入力欄は1つでよい。
 */
export function LoginPage() {
  const location = useLocation();
  const navigate = useNavigate();
  // 401 でここへ送られてきた場合、元の画面へ戻す
  const redirectTo = (location.state as { from?: string } | null)?.from ?? "/dashboard";
  const carriedEmail = (location.state as { email?: string } | null)?.email?.trim() ?? "";

  // **前回のユーザー名・メールアドレスを保持する。** ログアウトや
  // セッション切れのたびに打ち直させない（パスワードは保存しない）
  const [username, setUsername] = useState(
    () => carriedEmail || readLastLoginIdentifier() || readLastEmail(),
  );
  const [password, setPassword] = useState("");
  const [challengeToken, setChallengeToken] = useState<string | null>(null);
  const [trustDeviceDays, setTrustDeviceDays] = useState<number | null>(null);
  const [code, setCode] = useState("");
  const [rememberDevice, setRememberDevice] = useState(false);
  const [captchaToken, setCaptchaToken] = useState("");
  const [touched, setTouched] = useState({ username: false, password: false });
  const recaptchaRef = useRef<ReCAPTCHA>(null);

  const login = useLogin();
  const loginMfa = useLoginMfa();

  const usernameError = touched.username
    ? validateRequired(username, "ユーザー名またはメールアドレス")
    : null;
  const passwordError = touched.password ? validateRequired(password, "パスワード") : null;
  const blockedReason = loginBlockedReason({
    username,
    password,
    recaptchaRequired,
    captchaToken,
  });

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setTouched({ username: true, password: true });
    if (
      validateRequired(username, "ユーザー名またはメールアドレス") !== null ||
      validateRequired(password, "パスワード") !== null ||
      blockedReason !== null
    ) {
      return;
    }
    const identifier = username.trim();
    rememberLoginIdentifier(identifier);
    if (identifier.includes("@")) rememberEmail(identifier);
    login.mutate(
      { username: identifier, password, recaptcha_token: captchaToken },
      {
        onSuccess: (result) => {
          if (result.mfa_required) {
            setChallengeToken(result.challenge_token);
            setTrustDeviceDays(result.trust_device_days ?? null);
            return;
          }
          void navigate(redirectTo, { replace: true });
        },
        onError: () => {
          // v2のトークンは1回使い切り・数分で失効するため、失敗後は
          // チェックボックスをやり直させる。
          recaptchaRef.current?.reset();
          setCaptchaToken("");
        },
      },
    );
  };

  const handleSubmitCode = (event: React.FormEvent) => {
    event.preventDefault();
    if (challengeToken === null) return;
    loginMfa.mutate(
      { challenge_token: challengeToken, code, remember_device: rememberDevice },
      {
        onSuccess: () => {
          void navigate(redirectTo, { replace: true });
        },
      },
    );
  };

  if (challengeToken !== null) {
    const display = loginMfa.error ? describeError(loginMfa.error) : null;
    const codeError = validateMfaCode(code);

    return (
      <div className="auth-page flex min-h-screen items-center justify-center bg-slate-50 px-4 dark:bg-slate-950">
        <PublicLanguagePicker />
        <div className="w-full max-w-sm">
          <div className="mb-6 text-center">
            <h1 className="text-lg font-semibold tracking-tight">認証コードの入力</h1>
          </div>

          <form
            onSubmit={handleSubmitCode}
            className="auth-card rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900"
            noValidate
          >
            <div className="flex flex-col gap-4">
              <p className="text-sm text-slate-600 dark:text-slate-400">
                認証アプリに表示されている6桁のコードを入力してください。認証アプリが使えない場合は、代わりに復旧コードを入力できます。
              </p>

              <div>
                <label htmlFor="code" className="block text-sm font-medium">
                  コード
                </label>
                <input
                  id="code"
                  name="code"
                  type="text"
                  inputMode="text"
                  autoComplete="one-time-code"
                  required
                  autoFocus
                  value={code}
                  onChange={(event) => setCode(event.target.value)}
                  className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm focus:border-sky-500 dark:border-slate-600 dark:bg-slate-950"
                />
              </div>

              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={rememberDevice}
                  onChange={(event) => setRememberDevice(event.target.checked)}
                />
                {rememberDeviceLabel(trustDeviceDays)}
              </label>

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
                disabled={loginMfa.isPending || codeError !== null}
                className="rounded bg-sky-600 px-3 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {loginMfa.isPending ? "確認中…" : "ログイン"}
              </button>

              {codeError && !loginMfa.isPending && (
                <p role="status" className="text-xs text-slate-500 dark:text-slate-400">
                  認証コードを入力すると確認できます。
                </p>
              )}

              <button
                type="button"
                onClick={() => {
                  setChallengeToken(null);
                  setCode("");
                  setRememberDevice(false);
                }}
                className="text-center text-sm text-sky-700 underline dark:text-sky-400"
              >
                ユーザー名・パスワードの入力からやり直す
              </button>
            </div>
          </form>
        </div>
        <CompanyCredit placement="auth" />
      </div>
    );
  }

  const display = login.error ? describeError(login.error) : null;
  const fieldMessages = fieldErrorMap(login.error);

  return (
    <div className="auth-page flex min-h-screen items-center justify-center bg-slate-50 px-4 dark:bg-slate-950">
      <PublicLanguagePicker />
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <span className="brand-mark auth-brand" aria-hidden="true">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <rect x="5" y="3" width="14" height="16" rx="4" />
              <path d="M5 11h14M9 19l-2 3m8-3 2 3M9 7h6" />
              <path d="M8.5 15h.01m6.99 0h.01" strokeWidth="3" />
            </svg>
          </span>
          <h1 className="text-lg font-semibold tracking-tight">{PRODUCT_TITLE}</h1>
          <p className="mt-1 text-xs text-slate-500">
            公共交通運行情報標準データ仕様（GTFS-JP）第 4.0 版（GTFS Static）対応
          </p>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            ベータ版です。機能や画面は予告なく変更される場合があります。
          </p>
        </div>

        <form
          onSubmit={handleSubmit}
          className="auth-card rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900"
          noValidate
        >
          <div className="flex flex-col gap-4">
            <div>
              <label htmlFor="username" className="block text-sm font-medium">
                ユーザー名またはメールアドレス
              </label>
              <input
                id="username"
                name="username"
                type="text"
                autoComplete="username"
                required
                autoFocus
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                onBlur={() => {
                  setTouched((current) => ({ ...current, username: true }));
                  rememberLoginIdentifier(username);
                }}
                aria-invalid={
                  usernameError !== null || fieldMessages.username !== undefined
                }
                className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm focus:border-sky-500 dark:border-slate-600 dark:bg-slate-950"
              />
              {usernameError && (
                <p className="mt-1 text-xs text-red-700 dark:text-red-400">{usernameError}</p>
              )}
              {fieldMessages.username && (
                <p className="mt-1 text-xs text-red-700 dark:text-red-400">
                  {fieldMessages.username}
                </p>
              )}
            </div>

            <div>
              <label htmlFor="password" className="block text-sm font-medium">
                パスワード
              </label>
              <input
                id="password"
                name="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                onBlur={() => setTouched((current) => ({ ...current, password: true }))}
                aria-invalid={
                  passwordError !== null || fieldMessages.password !== undefined
                }
                className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm focus:border-sky-500 dark:border-slate-600 dark:bg-slate-950"
              />
              {passwordError && (
                <p className="mt-1 text-xs text-red-700 dark:text-red-400">{passwordError}</p>
              )}
              {fieldMessages.password && (
                <p className="mt-1 text-xs text-red-700 dark:text-red-400">
                  {fieldMessages.password}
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
              disabled={login.isPending || blockedReason !== null}
              className="rounded bg-sky-600 px-3 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
            >
              {login.isPending ? "ログイン中…" : "ログイン"}
            </button>

            {blockedReason && !login.isPending && (
              <p role="status" className="text-xs text-slate-500 dark:text-slate-400">
                {blockedReason}
              </p>
            )}

            <Link
              to="/forgot-password"
              state={{ email: username.trim() }}
              className="text-center text-sm text-sky-700 underline dark:text-sky-400"
            >
              パスワードを忘れた方はこちら
            </Link>

            <Link
              to="/signup"
              state={{ email: username.trim() }}
              className="text-center text-sm text-sky-700 underline dark:text-sky-400"
            >
              アカウントをお持ちでない方はこちら
            </Link>

            <Link
              to="/manual?doc=start"
              className="text-center text-sm text-sky-700 underline dark:text-sky-400"
            >
              使い方（オンラインマニュアル）はこちら
            </Link>
          </div>
        </form>
      </div>
      <CompanyCredit placement="auth" />
    </div>
  );
}
