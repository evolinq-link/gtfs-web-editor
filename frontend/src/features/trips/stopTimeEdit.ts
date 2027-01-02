/**
 * 停車時刻の編集（Trip Editor）の純関数。
 *
 * 画面の入力検証・後続シフト量の計算をここへ集め、コンポーネントテストなしでも
 * 境界（空欄 / 00:00:00 / 24 時間超）を単体テストできるようにする。
 */

import { GTFS_TIME_PATTERN } from "../tables/useRowEditing";

export function toSeconds(value: string): number | null {
  const trimmed = value.trim();
  if (!GTFS_TIME_PATTERN.test(trimmed)) return null;
  const [hours = 0, minutes = 0, seconds = 0] = trimmed.split(":").map(Number);
  return hours * 3600 + minutes * 60 + seconds;
}

export function formatSeconds(total: number): string {
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  return [hours, minutes, seconds].map((part) => String(part).padStart(2, "0")).join(":");
}

export function validateTimes(
  arrival: string,
  departure: string,
): { arrival: string | null; departure: string | null } {
  const arrivalBlank = arrival.trim() === "";
  const departureBlank = departure.trim() === "";
  const arrivalSeconds = arrivalBlank ? null : toSeconds(arrival);
  const departureSeconds = departureBlank ? null : toSeconds(departure);
  const format = "H:MM:SS で入力してください（24 時間超も可）";

  return {
    arrival: arrivalBlank || arrivalSeconds !== null ? null : format,
    departure:
      departureBlank || departureSeconds !== null
        ? arrivalSeconds !== null && departureSeconds !== null && departureSeconds < arrivalSeconds
          ? "出発は到着以降にしてください"
          : null
        : format,
  };
}

/**
 * 停車順に沿って時刻が逆行していないか（前の出発 ≦ 次の到着）。
 *
 * 戻り値は逆行する行の index → メッセージ。サーバの Validation と同じ規則
 * （到着が空欄なら出発、出発が空欄なら到着を使う）で見る。
 */
export function validateStopTimeOrder(
  rows: { arrival: string; departure: string }[],
): Map<number, string> {
  const errors = new Map<number, string>();
  let previous: { index: number; departure: number } | null = null;

  rows.forEach((row, index) => {
    const arrivalBlank = row.arrival.trim() === "";
    const departureBlank = row.departure.trim() === "";
    const arrival = arrivalBlank ? null : toSeconds(row.arrival);
    const departure = departureBlank ? null : toSeconds(row.departure);
    const effectiveArrival = arrival ?? departure;
    const effectiveDeparture = departure ?? arrival;

    if (
      effectiveArrival !== null &&
      previous !== null &&
      effectiveArrival < previous.departure
    ) {
      errors.set(
        index,
        `前の停車（順 ${previous.index + 1}）の出発 ${formatSeconds(previous.departure)} より前です`,
      );
    }
    previous =
      effectiveDeparture !== null ? { index, departure: effectiveDeparture } : null;
  });

  return errors;
}

/**
 * 元の到着・出発のどちらかが空欄なら後続追従はできない。
 * **空欄を 0 秒として扱わない**（08:00:00 を入れただけで 8 時間ずれるため）。
 */
export function followingUnavailableReason(
  originalArrival: string,
  originalDeparture: string,
): string | null {
  if (toSeconds(originalArrival) === null || toSeconds(originalDeparture) === null) {
    return "元の到着・出発時刻のどちらかが空欄のため、後続の停車は自動でずらせません。この停車だけを保存します。";
  }
  return null;
}

/**
 * 後続へ適用するシフト量（秒）。
 *
 * 出発の差を優先し、出発が変わっていなければ到着の差を使う。
 * いずれかが空欄・不正なら null を返し、**0 として扱わない**。
 * `00:00:00` は 0 秒として有効に扱う（空欄とは区別する）。
 */
export function followingDelta(
  originalArrival: string,
  originalDeparture: string,
  arrival: string,
  departure: string,
): number | null {
  const oldArrival = toSeconds(originalArrival);
  const oldDeparture = toSeconds(originalDeparture);
  const newArrival = toSeconds(arrival);
  const newDeparture = toSeconds(departure);
  if (
    oldArrival === null ||
    oldDeparture === null ||
    newArrival === null ||
    newDeparture === null
  ) {
    return null;
  }
  const departureDelta = newDeparture - oldDeparture;
  if (departureDelta !== 0) return departureDelta;
  return newArrival - oldArrival;
}
