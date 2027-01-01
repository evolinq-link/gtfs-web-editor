import { renderHook, act } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ColumnSpec } from "../../api/types";
import { buildPayload, hasDraftChanges, useRowEditing, validateCell } from "./useRowEditing";

const title = { name: "trip_headsign", type: "text", max_length: null } as ColumnSpec;
const route = { ...title, name: "route_id", type: "foreign_id", references: "routes.txt" };
const date = { name: "start_date", type: "date", requirement: "必須" } as ColumnSpec;

describe("行編集の保存契約", () => {
  it("元行を保持して、変更していない参照をPATCHから除外する", () => {
    const { result } = renderHook(() => useRowEditing());
    const row = { pk: 1, version: 2, route_id: { pk: 3 }, trip_headsign: "旧" };
    act(() => result.current.start(row, [title, route]));
    expect(hasDraftChanges(result.current.edit)).toBe(false);
    act(() => result.current.change(title, "新"));
    const draft = result.current.edit!;
    expect(hasDraftChanges(draft)).toBe(true);
    expect(draft.original).toEqual(row);
    expect(buildPayload([title, route], draft, draft.original!)).toEqual({ trip_headsign: "新" });
    act(() => result.current.change(title, "旧"));
    expect(hasDraftChanges(result.current.edit)).toBe(false);
  });

  it("実在する日付を検証する", () => {
    expect(validateCell(date, "20280229")).toBeNull();
    expect(validateCell(date, "20260229")).not.toBeNull();
    expect(validateCell(date, "20260230")).not.toBeNull();
    expect(validateCell(date, "")).not.toBeNull();
  });
});
