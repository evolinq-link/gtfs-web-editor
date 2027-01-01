/**
 * 「前回、地図で選んだ位置」の保存（UI 設計 6-2 / 7章）。
 *
 * **停留所は 1 つずつ作るものではない。** 1 つの路線ぶんの標柱を続けて作る間、
 * 地図は同じ町の同じ通りを見ていることになる。それでも毎回 Dataset 全体から
 * 始めると、同じ拡大操作を停留所の数だけ繰り返させる。
 *
 * ズームも一緒に覚える。位置だけ戻しても縮尺が広域のままでは、結局もう一度
 * 拡大することになる。
 *
 * Dataset ごとに分ける。別の事業者のフィードを開いたときに前の町が出ると、
 * **座標を取り違えたのかと疑わせる。** サーバへ持たせないのは
 * `tableSettings` と同じ理由（個人の作業状態で、共有する価値が薄い）。
 */

const PREFIX = "gtfs-server.lastLocation";

export interface LastLocation {
  lat: number;
  lon: number;
  zoom: number;
}

function keyOf(datasetId: number): string {
  return `${PREFIX}.${datasetId}`;
}

export function loadLastLocation(datasetId: number): LastLocation | null {
  try {
    const raw = window.localStorage.getItem(keyOf(datasetId));
    if (!raw) return null;

    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return null;

    const candidate = parsed as Partial<LastLocation>;
    const { lat, lon, zoom } = candidate;
    // 壊れた値で地図を海の上へ飛ばさない（範囲まで見る）
    if (typeof lat !== "number" || !Number.isFinite(lat) || Math.abs(lat) > 90) return null;
    if (typeof lon !== "number" || !Number.isFinite(lon) || Math.abs(lon) > 180) return null;

    return {
      lat,
      lon,
      zoom: typeof zoom === "number" && zoom >= 1 && zoom <= 22 ? zoom : 17,
    };
  } catch {
    // localStorage が使えない環境（プライベートモード等）では覚えないだけ
    return null;
  }
}

export function saveLastLocation(datasetId: number, value: LastLocation): void {
  try {
    window.localStorage.setItem(keyOf(datasetId), JSON.stringify(value));
  } catch {
    // 覚えられないだけで、位置の指定そのものは成立する
  }
}
