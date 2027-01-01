import { forwardRef } from "react";
import ReCAPTCHA from "react-google-recaptcha";

import { RECAPTCHA_SITE_KEY, recaptchaRequired } from "../lib/recaptcha";

/**
 * Google reCAPTCHA v2（チェックボックス）。ログイン・サインアップ要求・
 * パスワードリセット要求のスパム対策（API 設計 3-1 拡張）。
 *
 * **サイトキー未設定なら何も描画しない。** バックエンドも
 * `recaptcha_configured` が false の間は検証をスキップするので、開発環境
 * 等で鍵を用意していなくても今まで通り使える（要求されない）。
 */
export const Recaptcha = forwardRef<ReCAPTCHA, { onChange: (token: string | null) => void }>(
  function Recaptcha({ onChange }, ref) {
    if (!recaptchaRequired) return null;
    return <ReCAPTCHA ref={ref} sitekey={RECAPTCHA_SITE_KEY} onChange={onChange} />;
  },
);

export default Recaptcha;
