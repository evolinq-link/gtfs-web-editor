import type { EnumValue } from "../api/types";

/**
 * 列挙の選択肢の書き方（UI 設計 6-2）。
 *
 * **値を先に置く。** `バス（3）` ではなく `3. バス` にする。
 *
 * 理由はキーボード操作である。`<select>` は選択肢の**先頭からの一致**で
 * 絞り込む（type-ahead）。ラベルを先に置くと `バス` と打つ必要があり、
 * **日本語入力では `<select>` に入力できない**（IME が開かない）。値を先に
 * 置けば `3` の 1 打で選べる。
 *
 * 一覧の表示（`Cell`）は逆に**名前を主**にする。読むためのものであり、
 * そこでは `バス (3)` のほうが速く読める。**打つための順序と読むための順序は
 * 別**であり、揃える必要はない。
 */
export function enumOptionLabel(item: EnumValue): string {
  return `${item.value}. ${item.label}`;
}
