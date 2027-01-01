/**
 * HTML へ埋め込む文字列をエスケープする。
 *
 * Leaflet の `bindTooltip` / `bindPopup` は文字列を `innerHTML` として解釈する。
 * 取り込んだ GTFS の名称など、利用者が持ち込める値は必ずこれを通す。
 */
export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
