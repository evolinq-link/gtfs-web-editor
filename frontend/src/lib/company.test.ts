import { describe, expect, it } from "vitest";

import { isCompanyLinksEnabled } from "./company";

describe("isCompanyLinksEnabled", () => {
  it("未設定と true は表示する", () => {
    expect(isCompanyLinksEnabled(undefined)).toBe(true);
    expect(isCompanyLinksEnabled("")).toBe(true);
    expect(isCompanyLinksEnabled("true")).toBe(true);
  });

  it("false 系の値は表示しない", () => {
    expect(isCompanyLinksEnabled("false")).toBe(false);
    expect(isCompanyLinksEnabled(" FALSE ")).toBe(false);
    expect(isCompanyLinksEnabled("0")).toBe(false);
    expect(isCompanyLinksEnabled("off")).toBe(false);
    expect(isCompanyLinksEnabled("no")).toBe(false);
  });
});
