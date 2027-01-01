import L from "leaflet";
import { useEffect } from "react";

import { useMap } from "../../lib/leafletMap";
import { tileConfig } from "./mapConfig";
import type { TileLoadState } from "./useTileLoadState";

/**
 * 地図タイルのレイヤー。Leaflet の `L.tileLayer` を直接使う。
 *
 * `state.attempt` が変わったらレイヤーを作り直してタイルを再取得する。
 * 出典表記は必ず渡す。
 */
export function MapTileLayer({
  state,
}: {
  state: Pick<TileLoadState, "attempt" | "markFailed" | "clearFailed">;
}) {
  const map = useMap();
  const { attempt, markFailed, clearFailed } = state;

  useEffect(() => {
    const layer = L.tileLayer(tileConfig.url, {
      attribution: tileConfig.attribution,
      maxZoom: tileConfig.maxZoom,
    });
    layer.on("tileerror", () => markFailed());
    layer.on("tileload", () => clearFailed());
    layer.addTo(map);

    return () => {
      // 引数なしの off() は使わない。Leaflet が地図側のイベントを解除するために
      // 登録した remove ハンドラまで消え、外したレイヤーにイベントが届いて落ちる。
      try {
        layer.remove();
      } catch {
        // 親の map.remove() が先に走っても例外にしない。
      }
      layer.off();
    };
  }, [map, attempt, markFailed, clearFailed]);

  return null;
}

/**
 * タイル取得に失敗したときの日本語案内と再試行ボタン。
 *
 * 地図の上に重ねて表示する。地図全体を隠さない（道路や停留所など、既に取得できている
 * 情報は読めるようにしておく）。
 */
export function TileErrorNotice({
  onRetry,
  compact = false,
}: {
  onRetry: () => void;
  compact?: boolean;
}) {
  return (
    <div
      role="alert"
      className={`absolute left-2 right-2 top-2 z-[1000] flex flex-wrap items-center gap-2 rounded border border-amber-300 bg-amber-50/95 text-amber-900 shadow-sm dark:border-amber-800 dark:bg-amber-950/95 dark:text-amber-100 ${
        compact ? "px-2 py-1 text-xs" : "px-3 py-2 text-sm"
      }`}
    >
      <span className="min-w-0 flex-1">
        地図タイルを読み込めませんでした。通信状態を確認して再試行してください。
      </span>
      <button
        type="button"
        onClick={onRetry}
        className="shrink-0 rounded border border-amber-400 bg-white px-2 py-0.5 text-xs font-medium text-amber-900 hover:bg-amber-100 dark:border-amber-700 dark:bg-amber-900 dark:text-amber-100 dark:hover:bg-amber-800"
      >
        再試行
      </button>
    </div>
  );
}
