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

/** ISO 日時を「3日前」のような相対表記へ。 */
export function formatRelativeTime(iso: string, now = new Date()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const seconds = Math.round((now.getTime() - date.getTime()) / 1000);
  const formatter = new Intl.RelativeTimeFormat("ja", { numeric: "auto" });
  if (Math.abs(seconds) < 60) return formatter.format(-seconds, "second");
  const minutes = Math.round(seconds / 60);
  if (Math.abs(minutes) < 60) return formatter.format(-minutes, "minute");
  const hours = Math.round(minutes / 60);
  if (Math.abs(hours) < 24) return formatter.format(-hours, "hour");
  const days = Math.round(hours / 24);
  if (Math.abs(days) < 30) return formatter.format(-days, "day");
  const months = Math.round(days / 30);
  if (Math.abs(months) < 12) return formatter.format(-months, "month");
  return formatter.format(-Math.round(days / 365), "year");
}

/** 絶対日時（Asia/Tokyo、分まで）。相対表記に併記する。 */
export function formatAbsoluteDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("ja-JP", {
    timeZone: "Asia/Tokyo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
