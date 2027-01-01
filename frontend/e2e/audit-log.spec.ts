import { expect, test } from "@playwright/test";

import { authFile, csrfHeaders, e2eDatasetPath, e2eProjectId, requireRoles } from "./roles";

/**
 * 監査ログ画面（M11 / 要件26）。見られるのは Project のオーナーとシステム管理者。
 */
requireRoles();

test.describe("オーナー", () => {
  test.use({ storageState: authFile("owner") });

  test("行を変更すると、監査ログの先頭にその記録が出る", async ({ page }) => {
    const datasetPath = await e2eDatasetPath(page);
    const stops = (await (
      await page.request.get(`/api${datasetPath}/stops?page_size=1`)
    ).json()) as { items: { pk: number; version: number; stop_id: string }[] };
    const stop = stops.items[0];
    expect(stop, "停留所が 1 件以上あること").toBeDefined();
    const marker = `監査ログの確認 ${Date.now()}`;
    const updated = await page.request.patch(`/api${datasetPath}/stops/${stop.pk}`, {
      headers: await csrfHeaders(page),
      data: { stop_desc: marker, version: stop.version },
    });
    expect(updated.ok(), await updated.text()).toBe(true);

    await page.goto(`/projects/${await e2eProjectId(page)}`);
    await page.getByRole("link", { name: "監査ログ" }).click();
    await expect(page.getByRole("heading", { name: "監査ログ", level: 1 })).toBeVisible();

    const first = page.locator("tbody tr").first();
    await expect(first).toContainText("e2e-owner");
    await expect(first).toContainText("変更");
    await expect(first).toContainText(stop.stop_id);

    // Dataset で絞り込める（URL に残る）
    await page.getByLabel("Dataset").selectOption({ label: "E2E データ" });
    await expect(page).toHaveURL(/dataset=\d+/);
    await expect(page.locator("tbody tr").first()).toContainText(stop.stop_id);
  });
});

test.describe("編集者", () => {
  test.use({ storageState: authFile("editor") });

  test("入口は出ず、URL を開いても権限の理由が出る", async ({ page }) => {
    const projectId = await e2eProjectId(page);
    await page.goto(`/projects/${projectId}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByRole("link", { name: "監査ログ" })).toHaveCount(0);

    await page.goto(`/projects/${projectId}/audit-log`);
    await expect(page.getByText("監査ログを取得できませんでした。")).toBeVisible();
  });
});
