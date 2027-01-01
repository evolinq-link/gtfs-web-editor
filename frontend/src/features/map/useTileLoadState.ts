import { useCallback, useState } from "react";

/**
 * 地図タイルの読み込み状態。
 *
 * **全地図で同じ失敗案内・再試行を使う。** 地図ごとに状態管理を書くと、
 * エラー時の扱いがずれるため、フックをここで共有する。
 */
export interface TileLoadState {
  /** 再試行のたびに増やすキー。地図タイルレイヤーを貼り直すために使う。 */
  attempt: number;
  failed: boolean;
  retry: () => void;
  markFailed: () => void;
  clearFailed: () => void;
}

export function useTileLoadState(): TileLoadState {
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);
  const retry = useCallback(() => {
    setFailed(false);
    setAttempt((value) => value + 1);
  }, []);
  const markFailed = useCallback(() => setFailed(true), []);
  const clearFailed = useCallback(() => setFailed(false), []);
  return { attempt, failed, retry, markFailed, clearFailed };
}
