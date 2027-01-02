import { describe, expect, it } from "vitest";

import type { TableSpec } from "../../api/types";
import { rowLabel } from "./referenceValue";

describe("rowLabel", () => {
  it("参照の展開形になっている GTFS ID から表示名を取り出す（calendar）", () => {
    const spec = {
      primary_gtfs_id: "service_id",
      display_column: null,
      display_is_name: true,
    } as TableSpec;
    expect(
      rowLabel(
        { pk: 8, service_id_pk: 8, service_id: { pk: 8, service_id: "WEEKDAY" } },
        spec,
      ),
    ).toBe("WEEKDAY");
  });

  it("文字列の GTFS ID はそのまま出す", () => {
    const spec = { primary_gtfs_id: "trip_id", display_column: null } as TableSpec;
    expect(rowLabel({ pk: 1, trip_id: "宮川線_1" }, spec)).toBe("宮川線_1");
  });

  it("ID が取れないときだけ内部 pk に落とす", () => {
    expect(rowLabel({ pk: 8, service_id: null }, undefined)).toBe("#8");
  });
});
