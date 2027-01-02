import { expect, test } from "@playwright/test";

import { authFile, e2eDatasetPath, requireRoles } from "./roles";

/**
 * 計画の完了条件で追加した画面テスト。
 *
 * - 検索0件・検索解除・戻る/進むで URL・入力欄・表示行が一致する
 * - カーソル式ページ送りも戻る/進むで同じ行に戻る
 * - 遅延中に 0 件と表示せず、スケルトン/読み込み中を出す
 * - 通信失敗時にエラーと再試行を出し、再試行で復旧できる
 * - 地図タイル取得失敗時に日本語案内と再試行を出す
 * - 375px / 390px のモバイル幅で主要画面が横スクロールしない
 */

requireRoles();
test.use({ storageState: authFile("editor") });

test("検索0件・検索解除・戻る/進むでURLと入力欄と表示行が一致する", async ({ page }) => {
  const path = await e2eDatasetPath(page);
  await page.goto(`${path}/tables/stops`);
  await expect(page.getByRole("cell", { name: "S1", exact: true })).toBeVisible();

  const search = page.getByLabel("キーワード検索");
  await search.fill("存在しない停留所XYZ");
  await page.getByRole("button", { name: "検索", exact: true }).click();

  await expect(page).toHaveURL(/[?&]q=/);
  await expect(search).toHaveValue("存在しない停留所XYZ");
  await expect(page.getByText(/「存在しない停留所XYZ」に一致する.*はありません。/)).toBeVisible();

  await page.getByRole("button", { name: "検索を解除", exact: true }).click();
  await expect(page).not.toHaveURL(/[?&]q=/);
  await expect(search).toHaveValue("");
  await expect(page.getByRole("cell", { name: "S1", exact: true })).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/[?&]q=/);
  await expect(search).toHaveValue("存在しない停留所XYZ");
  await expect(page.getByText(/「存在しない停留所XYZ」に一致する.*はありません。/)).toBeVisible();

  await page.goForward();
  await expect(page).not.toHaveURL(/[?&]q=/);
  await expect(search).toHaveValue("");
  await expect(page.getByRole("cell", { name: "S1", exact: true })).toBeVisible();
});

test("カーソル式ページ送りを戻る/進むで同じ行に復元できる", async ({ page }) => {
  const path = await e2eDatasetPath(page);
  await page.goto(`${path}/tables/stop_times?page_size=1`);
  await expect(
    page.getByText("このテーブルは行数が多いため、ページ番号ではなくカーソルで送ります。"),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "次のページ" })).toBeEnabled();

  const row = page.locator("tbody tr").first();
  await expect(row).toContainText("07:00:00");

  await page.getByRole("button", { name: "次のページ" }).click();
  await expect(page).toHaveURL(/[?&]after=\d+/);
  await expect(page.locator("tbody tr").first()).toContainText("7:05");

  await page.goBack();
  await expect(page).not.toHaveURL(/[?&]after=/);
  await expect(page.locator("tbody tr").first()).toContainText("07:00:00");

  await page.goForward();
  await expect(page).toHaveURL(/[?&]after=\d+/);
  await expect(page.locator("tbody tr").first()).toContainText("7:05");
});

test("取得中は0件と表示せず、取得完了後に一覧を表示する", async ({ page }) => {
  const path = await e2eDatasetPath(page);
  let release: () => void = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(new RegExp(`/api${path}/stops(\\?|$)`), async (route) => {
    await gate;
    await route.continue();
  });

  await page.goto(`${path}/tables/stops`);
  await expect(page.getByText("件数を読み込み中…")).toBeVisible();
  await expect(page.getByText("0 件", { exact: true })).toHaveCount(0);

  release();
  await expect(page.getByRole("cell", { name: "S1", exact: true })).toBeVisible();
  await expect(page.getByText("件数を読み込み中…")).toHaveCount(0);
});

test("通信失敗時にエラーと再試行を出し、再試行で復旧できる", async ({ page }) => {
  const path = await e2eDatasetPath(page);
  let fail = true;
  await page.route(new RegExp(`/api${path}/stops(\\?|$)`), async (route) => {
    if (fail) await route.abort();
    else await route.continue();
  });

  await page.goto(`${path}/tables/stops`);
  await expect(page.getByText("行を読み込めませんでした。")).toBeVisible();

  fail = false;
  await page.getByRole("button", { name: "再試行" }).click();
  await expect(page.getByRole("cell", { name: "S1", exact: true })).toBeVisible();
});

test("地図タイル取得失敗時に日本語案内と再試行を出す", async ({ page }) => {
  const path = await e2eDatasetPath(page);
  await page.route(
    /cyberjapandata\.gsi\.go\.jp|tile\.openstreetmap\.org/,
    async (route) => {
      await route.abort();
    },
  );

  await page.goto(`${path}/map`);
  await expect(page.getByRole("alert")).toContainText("地図タイルを読み込めませんでした");
  await expect(page.getByRole("button", { name: "再試行" })).toBeVisible();
});

test.describe("モバイル幅", () => {
  for (const width of [375, 390]) {
    test(`${width}px で主要画面が横スクロールしない`, async ({ page }) => {
      await page.setViewportSize({ width, height: 812 });
      const path = await e2eDatasetPath(page);
      const urls = [
        path,
        `${path}/tables/stops`,
        `${path}/map`,
        `${path}/validation`,
        `${path}/export`,
        `${path}/readings`,
      ];
      for (const url of urls) {
        await page.goto(url, { waitUntil: "networkidle" });
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        );
        expect(overflow, `${width}px ${url}`).toBeLessThanOrEqual(1);
      }
    });
  }
});

test.describe("公開画面のモバイル幅", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  for (const width of [375, 390]) {
    test(`${width}px で公開画面が横スクロールしない`, async ({ page }) => {
      await page.setViewportSize({ width, height: 812 });
      for (const url of ["/", "/login", "/signup", "/manual?doc=guide", "/no-such-page-xyz"]) {
        await page.goto(url, { waitUntil: "networkidle" });
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        );
        expect(overflow, `${width}px ${url}`).toBeLessThanOrEqual(1);
      }
    });
  }
});
