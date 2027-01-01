import { describe, expect, it } from "vitest";

import { emptyImportSource, isSourceReady } from "./importSource";

function zip(name: string, size = 10, type = ""): File {
  return new File([new Uint8Array(size)], name, { type });
}

describe("isSourceReady", () => {
  it("ファイル未選択では送れない", () => {
    expect(isSourceReady({ ...emptyImportSource, source: "upload" }, undefined)).toBe(false);
  });

  it("ZIP なら送れる。拡張子が違っても application/zip なら送れる", () => {
    expect(isSourceReady({ ...emptyImportSource, file: zip("feed.ZIP") }, undefined)).toBe(true);
    expect(
      isSourceReady({ ...emptyImportSource, file: zip("feed", 10, "application/zip") }, undefined),
    ).toBe(true);
    expect(isSourceReady({ ...emptyImportSource, file: zip("feed.csv") }, undefined)).toBe(false);
  });

  it("上限を超えるファイルは送れない", () => {
    const limits = { max_upload_size: 5 } as Parameters<typeof isSourceReady>[1];
    expect(isSourceReady({ ...emptyImportSource, file: zip("feed.zip", 6) }, limits)).toBe(false);
  });

  it("URL は空白だけでは送れない", () => {
    expect(isSourceReady({ ...emptyImportSource, source: "url", url: "  " }, undefined)).toBe(false);
    expect(
      isSourceReady({ ...emptyImportSource, source: "url", url: "https://example.jp/g.zip" }, undefined),
    ).toBe(true);
  });
});
