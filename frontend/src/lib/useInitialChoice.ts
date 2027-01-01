import { useState } from "react";

/**
 * サーバの設定値を初期値にする選択（例: 出力する版）。
 *
 * `useState(server ?? fallback)` だと、**最初の描画の時点でまだ届いていない**
 * 設定値が無視される（その後に届いても初期値は変わらない）。ここでは、利用者が
 * まだ選んでいなければ、届いた設定値に合わせる。利用者が選んだ後は上書きしない。
 */
export function useInitialChoice<T>(
  server: T | null | undefined,
  fallback: T,
): [T, (next: T) => void] {
  const [chosen, setChosen] = useState<{ value: T } | null>(null);
  const value = chosen !== null ? chosen.value : (server ?? fallback);
  return [value, (next: T) => setChosen({ value: next })];
}
