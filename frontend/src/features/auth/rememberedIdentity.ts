/**
 * 最後に使ったユーザー名・メールアドレスの保持。
 *
 * **ログアウトやセッション切れのたびに打ち直させない。** パスワードや
 * セッションは保存しない。画面を開いたときの入力欄の初期値としてだけ使う。
 * localStorage が使えない環境では黙って諦める。
 */

const LOGIN_IDENTIFIER_KEY = "gtfs.auth.lastLoginIdentifier";
const EMAIL_KEY = "gtfs.auth.lastEmail";

function read(key: string): string {
  try {
    return window.localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function write(key: string, value: string): void {
  try {
    const trimmed = value.trim();
    if (trimmed === "") window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, trimmed);
  } catch {
    // プライベートモード等で保存できなくても入力自体は続けられる
  }
}

export function readLastLoginIdentifier(): string {
  return read(LOGIN_IDENTIFIER_KEY);
}

export function rememberLoginIdentifier(value: string): void {
  write(LOGIN_IDENTIFIER_KEY, value);
}

export function readLastEmail(): string {
  return read(EMAIL_KEY);
}

export function rememberEmail(value: string): void {
  write(EMAIL_KEY, value);
}
