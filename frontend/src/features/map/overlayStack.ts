import L from "leaflet";

/**
 * 地図画面の重なり順（下から上）。
 *
 * 主役は GTFS 側なので、GIS 分析データは必ずその下に敷く。停留所は形状の
 * 線の上に置く（線と重なる停留所をクリックできなくなるため）。
 */
export const OVERLAY_RANK = {
  gisPolygon: 0,
  gisPoint: 1,
  shape: 2,
  stop: 3,
} as const;

export type OverlayRank = (typeof OVERLAY_RANK)[keyof typeof OVERLAY_RANK];

const canvases = new WeakMap<L.Map, L.Canvas>();
const ranks = new WeakMap<L.Layer, OverlayRank>();
const pending = new WeakSet<L.Map>();

/**
 * 重なるレイヤが共有する Canvas。
 *
 * **レイヤごとに Canvas を分けない。** Canvas は地図全体を覆うので、分けると
 * 一番上の 1 枚がクリックをすべて受け取り、下のレイヤが押せなくなる。
 * 1 枚にまとめれば、Leaflet が描画順で一番上の図形を選ぶ。
 */
export function overlayCanvas(map: L.Map): L.Canvas {
  let canvas = canvases.get(map);
  if (canvas === undefined) {
    canvas = L.canvas({ padding: 0.3 });
    canvases.set(map, canvas);
  }
  return canvas;
}

function restack(map: L.Map): void {
  const paths: { path: L.Path; rank: OverlayRank }[] = [];
  map.eachLayer((layer) => {
    const rank = ranks.get(layer);
    if (rank !== undefined) paths.push({ path: layer as L.Path, rank });
  });
  // sort は安定なので、同じ段の中の順序は変わらない
  paths.sort((a, b) => a.rank - b.rank);
  for (const { path } of paths) path.bringToFront();
}

/**
 * 図形を決まった段に置く。**地図へ足す前に呼ぶ。**
 *
 * Canvas は後から足した図形を上に描くため、データの到着順やチェックの順で
 * 重なりが変わる。地図に載るたびに段の順へ並べ直す。クラスタの展開で後から
 * 載る点も、1 点ずつの `add` で拾う。
 */
export function stackPath(map: L.Map, path: L.Path, rank: OverlayRank): void {
  ranks.set(path, rank);
  path.on("add", () => {
    if (pending.has(map)) return;
    pending.add(map);
    // まとめて 1 回。描画（requestAnimationFrame）より先に走るのでちらつかない
    queueMicrotask(() => {
      pending.delete(map);
      restack(map);
    });
  });
}
