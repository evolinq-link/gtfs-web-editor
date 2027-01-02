import { describe, expect, it } from "vitest";

import type { StopPoint } from "../map/mapPoints";
import { addStop, moveStop, removeStopAt, selectedStopPks } from "./stopSelection";

function stop(pk: number): StopPoint {
  return {
    pk,
    stopId: `S${pk}`,
    stopName: `停留所${pk}`,
    locationType: 0,
    lat: 35 + pk / 100,
    lon: 139 + pk / 100,
  };
}

describe("stopSelection", () => {
  it("クリックした順に末尾へ追加し、同じ停留所も重複として残す", () => {
    const selected = addStop(addStop(addStop([], stop(1)), stop(2)), stop(1));
    expect(selected.map((item) => item.pk)).toEqual([1, 2, 1]);
  });

  it("指定した位置だけを削除する", () => {
    const selected = [stop(1), stop(2), stop(3)];
    expect(removeStopAt(selected, 1).map((item) => item.pk)).toEqual([1, 3]);
  });

  it("上下に並べ替え、端では変わらない", () => {
    const selected = [stop(1), stop(2), stop(3)];
    expect(moveStop(selected, 0, 1).map((item) => item.pk)).toEqual([2, 1, 3]);
    expect(moveStop(selected, 2, -1).map((item) => item.pk)).toEqual([1, 3, 2]);
    expect(moveStop(selected, 0, -1)).toBe(selected);
    expect(moveStop(selected, 2, 1)).toBe(selected);
  });

  it("選択済みの停留所 pk を集合で返す", () => {
    const selected = [stop(1), stop(2), stop(1)];
    expect([...selectedStopPks(selected)].sort()).toEqual([1, 2]);
  });
});
