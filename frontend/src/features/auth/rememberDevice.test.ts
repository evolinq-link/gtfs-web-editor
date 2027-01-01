import { describe, expect, it } from "vitest";

import { rememberDeviceLabel } from "./rememberDevice";

describe("rememberDeviceLabel", () => {
  it("サーバが返した日数で表示する", () => {
    expect(rememberDeviceLabel(7)).toBe("この端末を7日間記憶する（次回からコード入力を省略）");
    expect(rememberDeviceLabel(30)).toContain("30日間");
  });

  it("日数が分からなければ日数を言わない", () => {
    expect(rememberDeviceLabel(null)).toBe("この端末を記憶する（次回からコード入力を省略）");
    expect(rememberDeviceLabel(undefined)).not.toMatch(/\d/);
  });
});
