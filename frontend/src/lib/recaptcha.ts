/**
 * reCAPTCHA v2 のサイトキー（公開情報）。ビルド時に埋め込まれる
 * （`VITE_RECAPTCHA_SITE_KEY`）。未設定なら `Recaptcha` コンポーネントは
 * 何も描画せず、フォーム側もトークンを必須にしない
 * （バックエンドの `recaptcha_configured` と対で「未設定なら要求しない」）。
 */
export const RECAPTCHA_SITE_KEY = import.meta.env.VITE_RECAPTCHA_SITE_KEY ?? "";
export const recaptchaRequired = RECAPTCHA_SITE_KEY !== "";
