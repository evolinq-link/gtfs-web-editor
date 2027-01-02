import type { StopPoint } from "../map/mapPoints";

/**
 * 地図で選んだ停留所の並び（停車順）を扱う純粋な関数。
 *
 * 同じ停留所を 2 回選ぶ折り返し便を許すため、pk の重複は消さない。
 */

/**
 * 末尾へ追加する。**直前に選んだ停留所と同じなら何もしない。**
 * 折り返しで同じ停留所をもう一度通ることはあるため、離れた位置の重複は許す。
 */
export function addStop(
  selected: StopPoint[],
  point: StopPoint,
): StopPoint[] {
  if (selected.length > 0 && selected[selected.length - 1]?.pk === point.pk) {
    return selected;
  }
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

/** ドラッグ＆ドロップで from の要素を to の位置へ移す。 */
export function moveStopTo(
  selected: StopPoint[],
  from: number,
  to: number,
): StopPoint[] {
  if (
    from === to ||
    from < 0 ||
    to < 0 ||
    from >= selected.length ||
    to >= selected.length
  ) {
    return selected;
  }
  const next = [...selected];
  const [moved] = next.splice(from, 1);
  if (moved === undefined) return selected;
  next.splice(to, 0, moved);
  return next;
}

export function selectedStopPks(selected: StopPoint[]): Set<number> {
  return new Set(selected.map((point) => point.pk));
}
