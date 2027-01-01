import { useEffect } from "react";
import { NavigationType, useLocation, useNavigationType } from "react-router-dom";

/**
 * 画面を移ったらメインペインの先頭へ戻す。
 *
 * **問題は「前の画面のスクロール位置が残る」ことである。** React Router は
 * 画面遷移でスクロール位置を動かさない（ブラウザの再読み込みとは違う）。
 * 数千行の表を下まで見た状態でサイドバーから別の表を選ぶと、新しい画面が
 * 途中から表示され、見出しも操作欄も画面外にある。「表示されない」と
 * 受け取られる。
 *
 * 動かさない場合が 2 つある。**どちらも利用者が位置を指定している。**
 *
 *   - `#` 付きのリンク: その位置へ飛ぶために書かれている
 *   - 戻る / 進む（`POP`）: ブラウザが元の位置を復元する。ここで先頭へ
 *     動かすと、一覧の途中から詳細を見て戻ったときに探し直しになる
 *
 * クエリだけの変化（`?page=2` / 絞り込み / 並び替え）でも動かさない。
 * `pathname` だけを見る。同じ画面での操作は、利用者が見ている場所を
 * 保ったほうが作業が続く。
 */
export function useScrollTopOnNavigate(): void {
  const { pathname, hash } = useLocation();
  const navigationType = useNavigationType();

  useEffect(() => {
    if (hash) return;
    if (navigationType === NavigationType.Pop) return;

    // 即座に動かす（`smooth` は長い表で描画と競合し、途中で止まって見える）
    window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  }, [pathname, hash, navigationType]);
}
