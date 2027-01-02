import type { StopPoint } from "../map/mapPoints";

/**
 * 地図で選んだ停留所の並び（停車順）を扱う純粋な関数。
 *
 * 同じ停留所を 2 回選ぶ折り返し便を許すため、pk の重複は消さない。
 */

export function addStop(
  selected: StopPoint[],
  point: StopPoint,
): StopPoint[] {
  return [...selected, point];
}

export function removeStopAt(
  selected: StopPoint[],
  index: number,
): StopPoint[] {
  return selected.filter((_, current) => current !== index);
}

/** 選択した停留所を 1 つ上（-1）または下（+1）へ動かす。端では変わらない。 */
export function moveStop(
  selected: StopPoint[],
  index: number,
  direction: -1 | 1,
): StopPoint[] {
  const target = index + direction;
  if (index < 0 || index >= selected.length) return selected;
  if (target < 0 || target >= selected.length) return selected;
  const next = [...selected];
  const current = next[index];
  const swap = next[target];
  if (current === undefined || swap === undefined) return selected;
  next[index] = swap;
  next[target] = current;
  return next;
}

export function selectedStopPks(selected: StopPoint[]): Set<number> {
  return new Set(selected.map((point) => point.pk));
}
