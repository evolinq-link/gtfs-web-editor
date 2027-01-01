import { useEffect } from "react";

/**
 * 編集中に Esc で抜けられるようにする（UI 設計 1-6）。
 *
 * **入力欄の中だけで拾っても足りない。** 「編集」ボタンを押した直後は
 * フォーカスがボタンにあり、表の余白をクリックすればどこにも無い。その状態で
 * Esc が効かないと「編集モードから抜けられない」ことになる。だから
 * `window` で拾う。
 *
 * 2 つだけ例外を置く。
 *
 *   1. **ダイアログが開いているときは何もしない。** `<dialog>` の Esc は
 *      ブラウザが閉止に使う。ここで一緒に編集も取り消すと、確認ダイアログを
 *      閉じただけで編集内容が消える
 *   2. **IME の変換中は無視する。** 変換の取り消しに Esc を使うため、
 *      1 回目の Esc で編集そのものが終わってしまうと日本語入力ができない
 */
export function useCancelOnEscape(active: boolean, onCancel: () => void): void {
  useEffect(() => {
    if (!active) return;

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (event.isComposing) return;
      if (document.querySelector("dialog[open]") !== null) return;

      event.preventDefault();
      onCancel();
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [active, onCancel]);
}
