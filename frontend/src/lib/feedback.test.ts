import { describe, expect, it } from "vitest";

import { FEEDBACK_FORM_URL, feedbackFormUrl, feedbackIssueUrl } from "./feedback";

describe("feedbackFormUrl", () => {
  it("未設定なら専用フォームにフォールバックする", () => {
    const url = feedbackFormUrl(undefined, true);
    expect(url).toContain(FEEDBACK_FORM_URL);
    expect(url).toContain("utm_content=feedback-menu");
  });

  it("設定した URL を使い UTM を付ける", () => {
    const url = feedbackFormUrl("https://evolinq.link/gtfs-feedback", true);
    expect(url).toContain("https://evolinq.link/gtfs-feedback");
    expect(url).toContain("utm_content=feedback-menu");
  });

  it("不正な URL は専用フォームにフォールバックする", () => {
    const url = feedbackFormUrl("javascript:alert(1)", true);
    expect(url).toContain(FEEDBACK_FORM_URL);
  });

  it("会社リンク非表示では null にする", () => {
    expect(feedbackFormUrl("https://evolinq.link/gtfs-feedback", false)).toBeNull();
  });
});

describe("feedbackIssueUrl", () => {
  it("未設定・空・不正な URL は null にする", () => {
    expect(feedbackIssueUrl(undefined)).toBeNull();
    expect(feedbackIssueUrl("   ")).toBeNull();
    expect(feedbackIssueUrl("javascript:alert(1)")).toBeNull();
  });

  it("設定した URL をそのまま返す", () => {
    expect(
      feedbackIssueUrl("https://github.com/evolinq-link/gtfs-web-editor/issues/new"),
    ).toBe("https://github.com/evolinq-link/gtfs-web-editor/issues/new");
  });
});
