import { expect, test } from "@playwright/test";
import { authFile, e2eDatasetPath, requireRoles } from "./roles";

test.describe("表編集の回帰", () => {
  test.use({ storageState: authFile("editor") });
  test.beforeEach(() => requireRoles());

  test("少数行でもPCでは表とページ操作が作業領域の下端まで届く", async ({ page }) => {
    const path = await e2eDatasetPath(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(path + "/tables/calendar");
    const panel = page.getByRole("region", { name: "表とページ操作" });
    await expect(panel.getByText("2026/04/01", { exact: true })).toBeVisible();
    const pager = panel.getByRole("combobox", { name: "表示件数" });
    await expect(pager).toBeInViewport();
    // 最下段は細いフッターなので、表の下端からフッターの上端までの隙間を測る
    const footer = page.getByRole("contentinfo");
    await expect(footer).toBeInViewport({ ratio: 1 });
    const gap = async () => {
      const panelBox = await panel.boundingBox();
      const footerBox = await footer.boundingBox();
      return panelBox && footerBox ? footerBox.y - (panelBox.y + panelBox.height) : Infinity;
    };
    await expect.poll(gap).toBeLessThan(40);
    expect(await gap()).toBeGreaterThanOrEqual(0);

    await page.setViewportSize({ width: 390, height: 844 });
    await pager.scrollIntoViewIfNeeded();
    await expect(pager).toBeInViewport();
    await expect(pager).toBeEnabled();
  });

  test("便の現在の参照を表示し、未変更Enterと取消で更新しない", async ({ page }) => {
    const path = await e2eDatasetPath(page);
    const writes: string[] = [];
    await page.route("**/api/datasets/**", async (route) => {
      const method = route.request().method();
      if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
        writes.push(method);
        await route.abort();
      } else {
        await route.continue();
      }
    });
    await page.goto(path + "/tables/trips");
    const row = page.getByRole("row").filter({ has: page.getByText("T1", { exact: true }) });
    await row.getByRole("button", { name: "編集", exact: true }).click();
    const editingRow = page
      .getByRole("row")
      .filter({ has: page.getByRole("textbox", { name: "便 ID", exact: true }) });
    const selections = editingRow.getByText("現在の選択:", { exact: false });
    await expect.poll(() => selections.count()).toBeGreaterThanOrEqual(2);
    const selectionCount = await selections.count();
    await page.keyboard.press("Enter");
    await expect(selections).toHaveCount(selectionCount);
    await page.getByRole("button", { name: "取消", exact: true }).first().click();
    await expect(row.getByRole("button", { name: "編集", exact: true })).toBeVisible();
    expect(writes).toEqual([]);
  });

  test("検索の応答待ちに旧行を表示せず、エラー時にリクエストIDを示す", async ({ page }) => {
    const path = await e2eDatasetPath(page);
    let finishRequest!: () => void;
    const gate = new Promise<void>((resolve) => { finishRequest = resolve; });
    await page.route((url) => url.pathname.endsWith(path + "/stops") && url.searchParams.get("q") === "slow", async (route) => {
      await gate;
      await route.fulfill({
        status: 500,
        headers: { "X-Request-ID": "editor-test-id" },
        json: { error: { code: "INTERNAL_ERROR", message: "取得できませんでした。" } },
      });
    });
    await page.goto(path + "/tables/stops");
    // 停留所は行ごとの「編集」ではなく、入力欄で直接編集する
    const stopNames = page.getByRole("textbox", { name: /^\d+行目 停留所名$/ });
    await expect(stopNames.first()).toHaveValue("サンプル駅前");
    try {
      const search = page.getByRole("searchbox", { name: "キーワード検索" });
      await search.fill("slow");
      await search.press("Enter");
      await expect(page).toHaveURL(/q=slow/);
      await expect(stopNames).toHaveCount(0);
      await expect(page.getByText("サンプル駅前")).toHaveCount(0);
    } finally {
      finishRequest();
    }
    await expect(page.getByText("リクエストID editor-test-id")).toBeVisible();
  });

  test("停留所の地図リンクは対象を保持し地図で強調する", async ({ page }) => {
    const path = await e2eDatasetPath(page);
    await page.goto(path + "/tables/stops");
    const link = page.getByRole("link", { name: "地図で見る", exact: true }).first();
    await expect(link).toBeInViewport();
    await link.click();
    await expect(page).toHaveURL(/focus_stop_id=[^&]+/);
    await expect(page.getByText(/^対象停留所 /).first()).toBeVisible();
  });

  test("編集中にEscで破棄するときは確認する", async ({ page }) => {
    const path = await e2eDatasetPath(page);
    await page.goto(path + "/tables/calendar");
    await expect(page.getByText("2026/04/01", { exact: true }).first()).toBeVisible();
    await page.getByRole("button", { name: "編集", exact: true }).first().click();
    const start = page.getByLabel("開始日", { exact: true });
    await start.fill("2026-04-02");
    await start.press("Escape");
    const dialog = page.getByRole("dialog", { name: "未保存の変更があります" });
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: "編集を続ける" }).click();
    await expect(start).toHaveValue("2026-04-02");
    await start.press("Escape");
    await dialog.getByRole("button", { name: "変更を破棄" }).click();
    await expect(page.getByRole("button", { name: "編集", exact: true }).first()).toBeVisible();
  });

  test("calendarの日付を編集し、移動取消で下書きを保持する", async ({ page }) => {
    const path = await e2eDatasetPath(page);
    await page.goto(path + "/tables/calendar");
    await expect(page.getByText("2026/04/01", { exact: true }).first()).toBeVisible();
    await page.getByRole("button", { name: "編集", exact: true }).first().click();
    const start = page.getByLabel("開始日", { exact: true });
    await expect(start).toHaveValue("2026-04-01");
    await expect(page.getByLabel("終了日", { exact: true })).toHaveValue("2026-09-30");
    await start.fill("2026-04-02");
    await expect(page.getByRole("searchbox", { name: "キーワード検索" })).toBeDisabled();
    await expect(page.getByRole("combobox", { name: "表示件数" })).toBeDisabled();
    await page.locator("aside").getByRole("link", { name: "概要", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "未保存の変更があります" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("button", { name: "保存して移動" })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "編集を続ける" })).toBeFocused();
    const box = await dialog.boundingBox();
    const viewport = page.viewportSize();
    expect(box).not.toBeNull();
    expect(viewport).not.toBeNull();
    if (box && viewport) {
      expect(Math.abs(box.x + box.width / 2 - viewport.width / 2)).toBeLessThan(2);
      expect(Math.abs(box.y + box.height / 2 - viewport.height / 2)).toBeLessThan(2);
    }
    await page.keyboard.press("Enter");
    await expect(dialog).not.toBeVisible();
    await expect(page).toHaveURL(/\/tables\/calendar$/);
    await expect(start).toHaveValue("2026-04-02");
    await page.locator("aside").getByRole("link", { name: "概要", exact: true }).click();
    await dialog.getByRole("button", { name: "破棄して移動" }).click();
    await expect(page).toHaveURL(new RegExp(path + "$"));
  });
});
