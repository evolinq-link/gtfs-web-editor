import { describe, expect, it } from "vitest";

import { escapeHtml } from "./escapeHtml";

describe("escapeHtml", () => {
  it("HTML として解釈される文字をエスケープする", () => {
    expect(escapeHtml(`<img src=x onerror="alert('x')">&`)).toBe(
      "&lt;img src=x onerror=&quot;alert(&#39;x&#39;)&quot;&gt;&amp;",
    );
  });

  it("通常の文字列はそのまま返す", () => {
    expect(escapeHtml("停留所 A")).toBe("停留所 A");
  });
});
