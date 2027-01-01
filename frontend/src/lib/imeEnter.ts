import { useCallback, useRef } from "react";
import type { KeyboardEvent } from "react";

/**
 * IME の変換確定と「保存の Enter」を区別する。
 *
 * **日本語入力のある画面では、これを外すと「変換したら保存された」になる。**
 * 停留所名・行先・読み仮名を打つ画面なので影響が大きい。
 *
 * 2 段構えで判定する。
 *
 *   1. `isComposing` — 変換中の Enter を除く（標準の手段）
 *   2. 直前の `compositionend` からの経過時間 — 確定直後に**もう 1 つ Enter が
 *      届くブラウザがある**ため、短時間は保存に使わない
 *
 * 判定を各画面に書き写すと、どこか 1 つで漏れる。ここに集約する。
 */

/** 変換確定の直後とみなす時間（ミリ秒）。 */
const GRACE_MS = 150;

export function useImeGuard(): {
  /** 入力欄の `onCompositionEnd` にそのまま渡す。 */
  onCompositionEnd: () => void;
  /** この Enter を「確定操作」として扱ってよいか。 */
  isCommitKey: (event: KeyboardEvent) => boolean;
} {
  const composedAt = useRef(0);

  const onCompositionEnd = useCallback(() => {
    composedAt.current = performance.now();
  }, []);

  const isCommitKey = useCallback((event: KeyboardEvent): boolean => {
    if (event.nativeEvent instanceof window.KeyboardEvent && event.nativeEvent.isComposing) {
      return false;
    }
    return performance.now() - composedAt.current >= GRACE_MS;
  }, []);

  return { onCompositionEnd, isCommitKey };
}
