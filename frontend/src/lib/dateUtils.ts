/** GTFS の日付形式（`YYYYMMDD`）に揃えた、月初・月末の計算。 */

/** 今日から `offset` ヶ月後の月の 1 日（`YYYYMMDD`）。 */
export function firstDayOfMonth(offset = 0): string {
  const now = new Date();
  const target = new Date(now.getFullYear(), now.getMonth() + offset, 1);
  const year = target.getFullYear();
  const month = String(target.getMonth() + 1).padStart(2, "0");
  return `${year}${month}01`;
}

/** 今日から `offset` ヶ月後の月の末日（`YYYYMMDD`）。 */
export function lastDayOfMonth(offset = 0): string {
  const now = new Date();
  const target = new Date(now.getFullYear(), now.getMonth() + offset + 1, 0);
  const year = target.getFullYear();
  const month = String(target.getMonth() + 1).padStart(2, "0");
  const day = String(target.getDate()).padStart(2, "0");
  return `${year}${month}${day}`;
}
