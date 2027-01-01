/**
 * ゾーン名 → 色。
 *
 * **名前から決める。** 並び順で色を割り当てると、ゾーンを 1 つ増やしただけで
 * 全部の色が変わる（地図を見ながらの作業で色が入れ替わると混乱する）。
 * 再読み込みしても同じ名前は同じ色になる。
 *
 * コンポーネントと同じファイルに置かない（react-refresh が効かなくなる）。
 */
const ZONE_COLORS = [
  "#0284c7",
  "#16a34a",
  "#d97706",
  "#dc2626",
  "#7c3aed",
  "#0891b2",
  "#65a30d",
  "#db2777",
];

/** ゾーンが未設定の停留所の色（灰）。 */
export const NO_ZONE_COLOR = "#94a3b8";

export function zoneColor(zone: string | null): string {
  if (!zone) return NO_ZONE_COLOR;
  let hash = 0;
  for (const char of zone) hash = (hash * 31 + char.charCodeAt(0)) % 997;
  return ZONE_COLORS[hash % ZONE_COLORS.length] ?? "#0284c7";
}
