/**
 * 地図上の形状（Shape）の件数表示を組み立てる純関数。
 *
 * **総数と表示数だけを並べると、差分の理由が分からない。**
 * 表示範囲外・座標なし・上限打ち切りのどれで隠れたのかを明示する。
 */

export interface DatasetShapeVisibility {
  /** Dataset 全体の形状数（座標なしを含む）。未取得は null。 */
  total: number | null;
  /** 座標が無く地図に出せない形状数。未取得は null。 */
  withoutGeometry: number | null;
  /** 表示範囲（bbox）内の形状数。未取得は null。 */
  inView: number | null;
  /** 実際に地図へ描いた形状数。 */
  displayed: number;
  /** 上限で打ち切られたか。 */
  truncated: boolean;
  /** 形状レイヤの表示チェックが入っているか。 */
  layerVisible: boolean;
  /** 取得中か。 */
  loading: boolean;
}

function formatCount(value: number): string {
  return value.toLocaleString("ja-JP");
}

export function describeDatasetShapes(state: DatasetShapeVisibility): string {
  if (state.loading) return "形状: 読み込み中…";

  if (!state.layerVisible) {
    if (state.total === null) return "形状: 非表示";
    return `形状: 非表示（全 ${formatCount(state.total)} 本）`;
  }

  const total = state.total ?? state.displayed;
  const withoutGeometry = state.withoutGeometry ?? 0;
  const withGeometry = Math.max(0, total - withoutGeometry);
  const inView = state.inView ?? withGeometry;
  const outOfView = Math.max(0, withGeometry - inView);
  const truncated = Math.max(0, inView - state.displayed);

  const reasons: string[] = [];
  if (outOfView > 0) reasons.push(`表示範囲外 ${formatCount(outOfView)} 本`);
  if (withoutGeometry > 0) reasons.push(`座標なし ${formatCount(withoutGeometry)} 本`);
  if (truncated > 0) reasons.push(`上限のため ${formatCount(truncated)} 本省略`);

  const base = `形状: 全 ${formatCount(total)} 本中 ${formatCount(state.displayed)} 本を表示`;
  return reasons.length > 0 ? `${base}（非表示: ${reasons.join(" / ")}）` : base;
}

export interface RouteShapeVisibility {
  total: number;
  displayed: number;
  truncated: boolean;
  loading: boolean;
}

export function describeRouteShapes(state: RouteShapeVisibility): string {
  if (state.loading) return "形状: 読み込み中…";

  const omitted = Math.max(0, state.total - state.displayed);
  const base = `形状: 路線の全 ${formatCount(state.total)} 本中 ${formatCount(
    state.displayed,
  )} 本を表示`;
  if (omitted === 0) return base;
  const reason = state.truncated ? "上限のため" : "表示できないため";
  return `${base}（${reason} ${formatCount(omitted)} 本省略）`;
}
