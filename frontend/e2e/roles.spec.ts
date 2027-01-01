import { expect, test, type Page } from "@playwright/test";

import {
  authFile,
  E2E_DATASET,
  E2E_PROJECT,
  e2eDatasetPath,
  e2eProjectId,
  requireRoles,
} from "./roles";

/**
 * 役割ごとの見え方（Project 内の役割で権限が決まる / 設計書 E-11）。
 * 利用者とデータは `python -m app.seed.e2e` が作る。
 */

async function openDataset(page: Page): Promise<string> {
  const path = await e2eDatasetPath(page);
  await page.goto(path);
  return path;
}

test.describe("閲覧者", () => {
  requireRoles();
  test.use({ storageState: authFile("viewer") });

  test("表の「+ 新規」は押せず、理由が出る", async ({ page }) => {
    await page.goto(`${await openDataset(page)}/tables/stops`);
    const add = page.getByRole("button", { name: "+ 新規" });
    await expect(add).toBeDisabled();
    await expect(add).toHaveAttribute("title", /Project の編集者以上/);
  });
});

test.describe("編集者", () => {
  requireRoles();
  test.use({ storageState: authFile("editor") });

  test("表の「+ 新規」と「+ 停留所を追加」を押せる", async ({ page }) => {
    const path = await openDataset(page);
    await page.goto(`${path}/tables/routes`);
    await expect(page.getByRole("button", { name: "+ 新規" })).toBeEnabled();
    // 停留所は表の中で直接追加するので、「+ 新規」の代わりに専用のボタンを出す
    await page.goto(`${path}/tables/stops`);
    await expect(page.getByRole("button", { name: "+ 停留所を追加" })).toBeEnabled();
    await expect(page.getByRole("button", { name: "+ 新規" })).toHaveCount(0);
  });
});

test.describe("オーナー", () => {
  requireRoles();
  test.use({ storageState: authFile("owner") });

  test("「GTFS を追加」は自分のプロジェクトを選んだ状態で始まる", async ({ page }) => {
    // 以前は作れない「新しいプロジェクトを作る」が選ばれた状態で始まっていた
    await page.goto("/new");
    await expect(page.getByRole("radio", { name: /既存のプロジェクトを使う/ })).toBeChecked();
    await expect(page.locator("main select").first()).toHaveValue(
      String(await e2eProjectId(page)),
    );
    await expect(page.getByRole("button", { name: "次へ" })).toBeEnabled();
  });

  test(`${E2E_PROJECT} の Dataset を開ける`, async ({ page }) => {
    await openDataset(page);
    await expect(page.getByRole("heading", { name: E2E_DATASET })).toBeVisible();
  });
});
