/**
 * Shape 編集の下書き状態（UI 設計 8章 / 要件20・21）。
 *
 * **保存するまでサーバへ送らない。** 地図上の 1 操作ごとに保存すると、
 * 「間違えた」を取り消せない。ここで下書きと履歴を持ち、Undo/Redo を
 * 効かせてから、利用者が明示的に保存する。
 *
 * React コンポーネントを持たない純関数だけを置く（テストしやすさと、
 * 地図コンポーネントの再生成を避けるため）。
 */

export interface DraftPoint {
  lat: number;
  lon: number;
  /** 取り込み時の shape_dist_traveled。編集では触らず、再計算で埋める。 */
  dist: number | null;
}

export interface DraftState {
  points: DraftPoint[];
  /** 元の点列。「変更あり」の判定と「破棄」に使う。 */
  original: DraftPoint[];
  past: DraftPoint[][];
  future: DraftPoint[][];
  /** 選択中の頂点。移動・削除・挿入の基準になる。 */
  selected: number | null;
}

/**
 * 履歴の上限。
 *
 * 数千点の配列を無制限に積むとタブのメモリを食う。50 手戻せれば
 * 手作業の取り消しには十分である。
 */
export const HISTORY_LIMIT = 50;

export type DraftAction =
  | { type: "load"; points: DraftPoint[] }
  | { type: "move"; index: number; lat: number; lon: number }
  | { type: "append"; lat: number; lon: number }
  | { type: "insert"; index: number; lat: number; lon: number }
  | { type: "remove"; index: number }
  | { type: "reverse" }
  | { type: "replace"; points: DraftPoint[] }
  | {
      type: "replaceRange";
      fromIndex: number;
      toIndex: number;
      points: DraftPoint[];
    }
  | { type: "select"; index: number | null }
  | { type: "undo" }
  | { type: "redo" }
  | { type: "reset" };

export function initialDraft(points: DraftPoint[] = []): DraftState {
  return { points, original: points, past: [], future: [], selected: null };
}

/** 履歴を 1 手進める。**future は必ず捨てる**（分岐した歴史を残さない）。 */
function commit(
  state: DraftState,
  points: DraftPoint[],
  selected: number | null,
): DraftState {
  const past = [...state.past, state.points].slice(-HISTORY_LIMIT);
  return { ...state, points, past, future: [], selected };
}

export function draftReducer(
  state: DraftState,
  action: DraftAction,
): DraftState {
  switch (action.type) {
    case "load":
      return initialDraft(action.points);

    case "move": {
      if (action.index < 0 || action.index >= state.points.length) return state;
      const points = state.points.map((point, index) =>
        index === action.index
          ? { ...point, lat: action.lat, lon: action.lon }
          : point,
      );
      return commit(state, points, action.index);
    }

    case "append": {
      const points = [
        ...state.points,
        { lat: action.lat, lon: action.lon, dist: null },
      ];
      return commit(state, points, points.length - 1);
    }

    case "insert": {
      // index の直後へ入れる（線分の途中に頂点を足す操作）
      const at = Math.max(0, Math.min(state.points.length, action.index + 1));
      const points = [...state.points];
      points.splice(at, 0, { lat: action.lat, lon: action.lon, dist: null });
      return commit(state, points, at);
    }

    case "remove": {
      if (action.index < 0 || action.index >= state.points.length) return state;
      const points = state.points.filter((_, index) => index !== action.index);
      return commit(state, points, null);
    }

    case "reverse":
      // 折り返し便の形状を作るときに使う。距離は逆順では意味を失うため落とす
      return commit(
        state,
        [...state.points].reverse().map((point) => ({ ...point, dist: null })),
        null,
      );

    case "replace":
      // 経路探索の結果や簡略化の結果で丸ごと差し替える。1 手として履歴に残す
      return commit(state, action.points, null);

    case "replaceRange": {
      // **選んだ区間（両端を含む）だけを経路探索の結果で差し替える。**
      // 「経路」モードで選んだ点の最小・最大 index が対象で、その間にあった
      // 中間点は探索結果に含まれるので丸ごと入れ替わる。両端の外は触らない
      const { fromIndex, toIndex, points: inserted } = action;
      if (
        fromIndex < 0 ||
        toIndex >= state.points.length ||
        fromIndex > toIndex ||
        inserted.length < 2
      ) {
        return state;
      }
      const points = [
        ...state.points.slice(0, fromIndex),
        ...inserted,
        ...state.points.slice(toIndex + 1),
      ];
      return commit(state, points, null);
    }

    case "select":
      return { ...state, selected: action.index };

    case "undo": {
      const previous = state.past.at(-1);
      if (previous === undefined) return state;
      return {
        ...state,
        points: previous,
        past: state.past.slice(0, -1),
        future: [state.points, ...state.future].slice(0, HISTORY_LIMIT),
        selected: null,
      };
    }

    case "redo": {
      const [next, ...rest] = state.future;
      if (next === undefined) return state;
      return {
        ...state,
        points: next,
        past: [...state.past, state.points].slice(-HISTORY_LIMIT),
        future: rest,
        selected: null,
      };
    }

    case "reset":
      return initialDraft(state.original);
  }
}

/** 変更があるか。座標は浮動小数なので厳密比較でよい（画面で作った値のみ）。 */
export function isDirty(state: DraftState): boolean {
  if (state.points.length !== state.original.length) return true;
  return state.points.some((point, index) => {
    const source = state.original[index];
    return (
      source === undefined ||
      point.lat !== source.lat ||
      point.lon !== source.lon
    );
  });
}

/** 概算の全長（メートル）。保存前に「長さが桁違いでないか」を見るため。 */
export function draftLengthM(points: DraftPoint[]): number {
  const EARTH_RADIUS_M = 6_371_000;
  let total = 0;
  for (let index = 1; index < points.length; index += 1) {
    const a = points[index - 1];
    const b = points[index];
    if (a === undefined || b === undefined) continue;
    const lat1 = (a.lat * Math.PI) / 180;
    const lat2 = (b.lat * Math.PI) / 180;
    const dLat = lat2 - lat1;
    const dLon = ((b.lon - a.lon) * Math.PI) / 180;
    const h =
      Math.sin(dLat / 2) ** 2 +
      Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
    total += 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
  }
  return total;
}

/**
 * クリック位置に最も近い線分の番号（挿入位置の決定）。
 *
 * 「線の途中に頂点を足す」操作では、近い**頂点**ではなく近い**線分**の後ろへ
 * 入れないと形が飛ぶ。経度は緯度で縮むため補正してから平面近似する。
 */
export function nearestSegment(
  points: DraftPoint[],
  lat: number,
  lon: number,
): number {
  let best = points.length - 1;
  let bestDistance = Number.POSITIVE_INFINITY;
  const scale = Math.cos((lat * Math.PI) / 180);

  for (let index = 0; index < points.length - 1; index += 1) {
    const a = points[index];
    const b = points[index + 1];
    if (a === undefined || b === undefined) continue;

    const ax = a.lon * scale;
    const ay = a.lat;
    const bx = b.lon * scale;
    const by = b.lat;
    const px = lon * scale;
    const py = lat;

    const dx = bx - ax;
    const dy = by - ay;
    const lengthSquared = dx * dx + dy * dy;
    const ratio =
      lengthSquared === 0
        ? 0
        : Math.max(
            0,
            Math.min(1, ((px - ax) * dx + (py - ay) * dy) / lengthSquared),
          );
    const distance = Math.hypot(px - (ax + ratio * dx), py - (ay + ratio * dy));

    if (distance < bestDistance) {
      bestDistance = distance;
      best = index;
    }
  }
  return best;
}

/**
 * クリック位置に最も近い**頂点**の番号（削除する頂点の決定）。
 *
 * 頂点は Canvas 描画（当たり判定が小さい）なので、「削除」モードでは
 * 正確にクリックさせるのではなく、地図のどこを押しても一番近い頂点を消す
 * （`nearestSegment` と同じ平面近似。半径での打ち切りはしない）。
 * `points` が空のときは呼び出し側で使わない前提とし、0 を返す。
 */
export function nearestPointIndex(points: DraftPoint[], lat: number, lon: number): number {
  let best = 0;
  let bestDistance = Number.POSITIVE_INFINITY;
  const scale = Math.cos((lat * Math.PI) / 180);
  const px = lon * scale;
  const py = lat;

  points.forEach((point, index) => {
    const dx = point.lon * scale - px;
    const dy = point.lat - py;
    const distance = Math.hypot(dx, dy);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = index;
    }
  });

  return best;
}

/** GeoJSON（[経度, 緯度]）から下書きへ。経路探索の結果を受けるため。 */
export function fromGeoJson(coordinates: [number, number][]): DraftPoint[] {
  return coordinates.map(([lon, lat]) => ({ lat, lon, dist: null }));
}

/** 緯度 1 度 ≒ 111km。メートル指定の許容誤差を度へ換算する（サーバ側と同じ定数）。 */
const METERS_PER_DEGREE = 111_000;

function perpendicularDistanceM(
  point: DraftPoint,
  start: DraftPoint,
  end: DraftPoint,
): number {
  const scale = Math.cos((point.lat * Math.PI) / 180);
  const px = point.lon * scale;
  const py = point.lat;
  const ax = start.lon * scale;
  const ay = start.lat;
  const bx = end.lon * scale;
  const by = end.lat;

  const dx = bx - ax;
  const dy = by - ay;
  const lengthSquared = dx * dx + dy * dy;
  const ratio =
    lengthSquared === 0
      ? 0
      : Math.max(
          0,
          Math.min(1, ((px - ax) * dx + (py - ay) * dy) / lengthSquared),
        );

  return (
    Math.hypot(px - (ax + ratio * dx), py - (ay + ratio * dy)) *
    METERS_PER_DEGREE
  );
}

/**
 * Douglas-Peucker で点を間引く（サーバ側 `shape_candidate_service.simplify` と同じ方針）。
 *
 * **画面側で行うのは、保存前に結果を見せて選ばせるため。** 何点になるかを
 * 見てから保存できるようにする（黙って間引くと「点が消えた」に見える）。
 * 端点は必ず残す。
 */
export function simplifyDraft(
  points: DraftPoint[],
  toleranceM: number,
): DraftPoint[] {
  if (toleranceM <= 0 || points.length < 3) return points;

  const keep = new Array<boolean>(points.length).fill(false);
  keep[0] = true;
  keep[points.length - 1] = true;
  const stack: [number, number][] = [[0, points.length - 1]];

  while (stack.length > 0) {
    const segment = stack.pop();
    if (segment === undefined) break;
    const [startIndex, endIndex] = segment;
    if (endIndex <= startIndex + 1) continue;

    const start = points[startIndex];
    const end = points[endIndex];
    if (start === undefined || end === undefined) continue;

    let farthest = -1;
    let farthestDistance = 0;
    for (let index = startIndex + 1; index < endIndex; index += 1) {
      const point = points[index];
      if (point === undefined) continue;
      const distance = perpendicularDistanceM(point, start, end);
      if (distance > farthestDistance) {
        farthest = index;
        farthestDistance = distance;
      }
    }

    if (farthestDistance > toleranceM && farthest > 0) {
      keep[farthest] = true;
      stack.push([startIndex, farthest], [farthest, endIndex]);
    }
  }

  return points.filter((_, index) => keep[index]);
}
