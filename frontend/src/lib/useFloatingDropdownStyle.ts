import { useLayoutEffect, useState } from "react";
import type { CSSProperties, RefObject } from "react";

/**
 * ドロップダウンを `position: fixed` で置くためのスタイルを計算する。
 *
 * **`overflow-x-auto` な祖先の中で開く一覧は素の `absolute` だと見切れる。**
 * CSS の仕様上、`overflow-x` を `visible` 以外にすると `overflow-y` も
 * 暗黙に `auto` になる（横スクロールのつもりの表が縦方向のクリップ領域にも
 * なる）。GTFS テーブル編集画面の表（`overflow-x-auto`）の中でこの手の
 * 一覧を開くと、まさにこれで下や右が切れる。
 *
 * `position: fixed` にすれば祖先の overflow に影響されない。ここでは
 * アンカー要素の位置を測り、下に十分な余白が無ければ上に開く。
 * `createPortal(document.body)` と組み合わせて使うことを想定している。
 */
/** 固定の幅（px）、または `"match-anchor"`（アンカー要素と同じ幅）。 */
export type FloatingDropdownWidth = number | "match-anchor";

export function useFloatingDropdownStyle(
  anchorRef: RefObject<HTMLElement | null>,
  open: boolean,
  width: FloatingDropdownWidth,
): CSSProperties | null {
  const [style, setStyle] = useState<CSSProperties | null>(null);

  useLayoutEffect(() => {
    if (!open) {
      setStyle(null);
      return;
    }

    const GAP = 4;
    const MARGIN = 8;
    const MAX_HEIGHT = 256;

    const update = () => {
      const anchor = anchorRef.current;
      if (!anchor) return;
      const rect = anchor.getBoundingClientRect();
      const viewportWidth = window.innerWidth;
      const viewportHeight = window.innerHeight;
      const widthPx = width === "match-anchor" ? rect.width : width;

      const spaceBelow = viewportHeight - rect.bottom - GAP - MARGIN;
      const spaceAbove = rect.top - GAP - MARGIN;
      // 下に収まらず、上のほうが広ければ上に開く
      const openUpward = spaceBelow < MAX_HEIGHT && spaceAbove > spaceBelow;
      const maxHeight = Math.max(120, Math.min(MAX_HEIGHT, openUpward ? spaceAbove : spaceBelow));
      const left = Math.min(Math.max(MARGIN, rect.left), viewportWidth - widthPx - MARGIN);

      setStyle({
        position: "fixed",
        left,
        width: widthPx,
        maxHeight,
        ...(openUpward
          ? { bottom: viewportHeight - rect.top + GAP }
          : { top: rect.bottom + GAP }),
      });
    };

    update();
    // スクロール（表自体の横スクロールも含む）・リサイズで測り直す
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
    };
  }, [open, anchorRef, width]);

  return style;
}
