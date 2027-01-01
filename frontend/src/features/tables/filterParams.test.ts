import { describe, expect, it } from "vitest";

import { parseFilterParams, withFilterParams } from "./filterParams";

describe("parseFilterParams", () => {
  it("列・演算子・値に分ける", () => {
    expect(parseFilterParams("shape_id:eq:SHP1")).toEqual([
      { column: "shape_id", op: "eq", value: "SHP1" },
    ]);
  });

  it("値の中の : は値として残す（25:30:00 のような時刻）", () => {
    expect(parseFilterParams("departure_time:gte:25:30:00")).toEqual([
      { column: "departure_time", op: "gte", value: "25:30:00" },
    ]);
  });

  it("複数を | で受け取り、形の崩れたものは捨てる", () => {
    expect(parseFilterParams("route_id:eq:R1||broken|:eq:x|stop_lat:isnull:true")).toEqual([
      { column: "route_id", op: "eq", value: "R1" },
      { column: "stop_lat", op: "isnull", value: "true" },
    ]);
  });
});

describe("withFilterParams", () => {
  it("f だけを書き換え、ほかのクエリは保つ", () => {
    const current = new URLSearchParams("page=3&sort=-stop_name&f=old:eq:1&q=駅");
    const next = withFilterParams(current, [
      { column: "location_type", op: "eq", value: "0" },
      { column: "", op: "eq", value: "作りかけ" },
    ]);
    expect(next.getAll("f")).toEqual(["location_type:eq:0"]);
    expect(next.get("sort")).toBe("-stop_name");
    expect(next.get("q")).toBe("駅");
    // 元のクエリは変えない
    expect(current.getAll("f")).toEqual(["old:eq:1"]);
  });

  it("書いたものを読み直すと同じ絞り込みになる（「戻る」で復元できる）", () => {
    const filters = [
      { column: "departure_time", op: "gte", value: "25:30:00" },
      { column: "trip_id", op: "eq", value: "平日_1" },
    ];
    const params = withFilterParams(new URLSearchParams(), filters);
    expect(parseFilterParams(params.getAll("f").join("|"))).toEqual(filters);
  });

  it("値に含まれる | を区切りと取り違えない", () => {
    const filters = [
      { column: "stop_name", op: "contains", value: "A|B" },
      { column: "stop_id", op: "eq", value: "S1" },
    ];
    const params = withFilterParams(new URLSearchParams(), filters);
    expect(parseFilterParams(params.getAll("f").join("|"))).toEqual(filters);
  });
});
