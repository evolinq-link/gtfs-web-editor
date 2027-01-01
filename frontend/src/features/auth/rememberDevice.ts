/**
 * MFA の「この端末を記憶する」の文言。
 *
 * **日数はサーバの設定（`MFA_TRUST_DEVICE_DAYS`）から出す。** 画面に「30日間」と
 * 書いておくと、設定を変えた環境で表示と実際の期間が食い違う。古いサーバなど
 * 日数が届かないときは日数を言わない（誤った数字を出さない）。
 */
export function rememberDeviceLabel(days: number | null | undefined): string {
  if (typeof days === "number" && days > 0) {
    return `この端末を${days}日間記憶する（次回からコード入力を省略）`;
  }
  return "この端末を記憶する（次回からコード入力を省略）";
}
