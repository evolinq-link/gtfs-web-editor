/**
 * 認証まわりのフォーム検証（純関数）。
 *
 * **送信ボタンを無効にするだけで終わらせない。** どの入力を直せば送れるかを
 * 画面に出すため、理由を文字列で返す。サーバ側の検証と同じ条件を先に
 * 確認し、無駄な往復と分かりにくい 422 を減らす。
 */

export const PASSWORD_MIN_LENGTH = 12;

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const USERNAME_PATTERN = /^[A-Za-z0-9._@-]+$/;

export function looksLikeEmail(value: string): boolean {
  return EMAIL_PATTERN.test(value.trim());
}

export function validateRequired(value: string, label: string): string | null {
  if (value.trim() === "") return `${label}を入力してください。`;
  return null;
}

export function validateEmail(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed === "") return "メールアドレスを入力してください。";
  if (!EMAIL_PATTERN.test(trimmed)) {
    return "メールアドレスの形式が正しくありません（例: name@example.com）。";
  }
  return null;
}

export function validateUsername(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed === "") return "ユーザー名を入力してください。";
  if (trimmed.length < 3 || trimmed.length > 64) {
    return "ユーザー名は 3 文字以上 64 文字以内で入力してください。";
  }
  if (!USERNAME_PATTERN.test(trimmed)) {
    return "ユーザー名は半角英数字と . _ @ - のみ使えます。";
  }
  return null;
}

export function validateNewPassword(value: string): string | null {
  if (value === "") return "新しいパスワードを入力してください。";
  if (value.length < PASSWORD_MIN_LENGTH) {
    return `パスワードは ${PASSWORD_MIN_LENGTH} 文字以上で入力してください。`;
  }
  return null;
}

export function validatePasswordConfirmation(
  password: string,
  confirmation: string,
): string | null {
  if (confirmation === "") return "確認用のパスワードを入力してください。";
  if (password !== confirmation) return "確認用のパスワードが一致しません。";
  return null;
}

export function validateMfaCode(value: string): string | null {
  if (value.trim() === "") return "認証コードを入力してください。";
  return null;
}

export interface LoginBlockedInput {
  username: string;
  password: string;
  recaptchaRequired: boolean;
  captchaToken: string;
}

/** ログインボタンが押せない理由。押せるなら null。 */
export function loginBlockedReason(input: LoginBlockedInput): string | null {
  if (input.username.trim() === "") {
    return "ユーザー名またはメールアドレスを入力するとログインできます。";
  }
  if (input.password === "") {
    return "パスワードを入力するとログインできます。";
  }
  if (input.recaptchaRequired && input.captchaToken === "") {
    return "認証（reCAPTCHA）を完了するとログインできます。";
  }
  return null;
}

/** メール送信フォーム（新規登録・パスワード再設定）の送信不可理由。 */
export function emailRequestBlockedReason(input: {
  email: string;
  recaptchaRequired: boolean;
  captchaToken: string;
  actionLabel: string;
}): string | null {
  if (input.email.trim() === "") {
    return `メールアドレスを入力すると${input.actionLabel}できます。`;
  }
  if (!looksLikeEmail(input.email)) {
    return "メールアドレスの形式が正しくありません（例: name@example.com）。";
  }
  if (input.recaptchaRequired && input.captchaToken === "") {
    return `認証（reCAPTCHA）を完了すると${input.actionLabel}できます。`;
  }
  return null;
}
