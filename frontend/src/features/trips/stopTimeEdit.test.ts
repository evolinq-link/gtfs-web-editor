import { describe, expect, it } from "vitest";

import {
  followingDelta,
  followingUnavailableReason,
  formatSeconds,
  toSeconds,
  validateStopTimeOrder,
  validateTimes,
} from "./stopTimeEdit";

describe("stopTimeEdit", () => {
  it("00:00:00 は空欄と区別して 0 秒として扱う", () => {
    expect(toSeconds("00:00:00")).toBe(0);
    expect(toSeconds("")).toBeNull();
    expect(followingUnavailableReason("00:00:00", "00:00:00")).toBeNull();
  });

  it("空欄の元時刻を 0 として扱わない（08:00:00 を入れても追従しない）", () => {
    expect(followingDelta("", "", "08:00:00", "08:00:00")).toBeNull();
    expect(followingUnavailableReason("", "08:00:00")).not.toBeNull();
    expect(followingUnavailableReason("08:00:00", "")).not.toBeNull();
  });

  it("出発の差を優先し、出発が同じなら到着の差を使う", () => {
    // 出発を +5 分
    expect(followingDelta("07:00:00", "07:00:00", "07:05:00", "07:05:00")).toBe(300);
    // 到着だけ +2 分（出発は元のまま）
    expect(followingDelta("07:00:00", "07:05:00", "07:02:00", "07:05:00")).toBe(120);
    // 停車時間を保つ（到着 +5 分、出発 +5 分）
    expect(followingDelta("07:00:00", "07:05:00", "07:05:00", "07:10:00")).toBe(300);
  });

  it("24 時間超の時刻を秒として計算する", () => {
    expect(toSeconds("25:30:00")).toBe(91_800);
    expect(formatSeconds(91_800)).toBe("25:30:00");
    expect(followingDelta("24:50:00", "24:50:00", "25:10:00", "25:10:00")).toBe(1_200);
  });

  it("片側だけ空欄の入力は形式エラーにせず、両方あるときだけ前後を検査する", () => {
    expect(validateTimes("", "")).toEqual({ arrival: null, departure: null });
    expect(validateTimes("08:00:00", "")).toEqual({ arrival: null, departure: null });
    expect(validateTimes("", "08:00:00")).toEqual({ arrival: null, departure: null });
    expect(validateTimes("08:00:00", "07:59:00").departure).toBe(
      "出発は到着以降にしてください",
    );
    expect(validateTimes("25:30:00", "26:00:00")).toEqual({ arrival: null, departure: null });
  });

  it("停車順に沿って前の出発より後の到着を要求する", () => {
    const errors = validateStopTimeOrder([
      { arrival: "10:10:00", departure: "10:10:00" },
      { arrival: "09:00:00", departure: "09:00:00" },
    ]);
    expect(errors.size).toBe(1);
    expect(errors.get(1)).toContain("前の停車（順 1）");
    expect(
      validateStopTimeOrder([
        { arrival: "07:00:00", departure: "07:00:00" },
        { arrival: "", departure: "" },
        { arrival: "07:10:00", departure: "07:10:00" },
      ]).size,
    ).toBe(0);
  });
});
