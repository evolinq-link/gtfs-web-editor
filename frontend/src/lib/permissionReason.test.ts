import { describe, expect, it } from "vitest";

import { disabledReason } from "./permissionReason";

describe("disabledReason", () => {
  it("権限があれば null（操作できる）", () => {
    expect(disabledReason("edit_gtfs", true)).toBeNull();
  });

  it("権限が無ければ、Project の役割で理由を言う", () => {
    const reason = disabledReason("edit_gtfs", false);
    expect(reason).toContain("Project の編集者以上");
    expect(reason).not.toContain("editor");
  });

  it("監査ログは Project のオーナー", () => {
    expect(disabledReason("view_audit", false)).toContain("Project のオーナー");
  });

  it("取り込み中と読み取り専用は、権限より先に理由になる", () => {
    expect(disabledReason("edit_gtfs", false, { busy: true })).toContain("取り込み処理中");
    expect(disabledReason("edit_gtfs", true, { readonly: true })).toContain("読み取り専用");
  });
});
