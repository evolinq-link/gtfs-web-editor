import { expect, test } from "@playwright/test";

import { authFile, e2eDatasetPath, requireRoles } from "./roles";

/**
 * 概要の「仕様の版」（B1-5）と、出力画面の既定の版（B1-10）。
 *
 * 取り込み結果は「確度が低い判定です。概要画面で直せます」と案内するが、以前は
 * 概要に直す入口が無かった。出力画面は、概要を先に読み込んでいないと Dataset の
 * 設定を無視して第4.0版を選んでいた。
 */
requireRoles();

test.describe("編集者", () => {
  test.use({ storageState: authFile("editor") });

  test("出力する版を変えると、出力画面の既定もそれになる", async ({ page }) => {
    const path = await e2eDatasetPath(page);
    await page.goto(path);
    const card = page.locator("section", { has: page.getByRole("heading", { name: "仕様の版" }) });

    await card.getByRole("button", { name: "変更" }).click();
    await card.getByLabel("出力する版（既定）").selectOption("as_imported");
    await card.getByRole("button", { name: "保存" }).click();
    await expect(card.getByText("取り込んだ構成のまま")).toBeVisible();

    try {
      // キャッシュの無い状態（新しいタブ）で出力画面を直接開く
      const fresh = await page.context().newPage();
      await fresh.goto(`${path}/export`);
      await expect(fresh.getByRole("radio", { name: /取り込んだ構成のまま/ })).toBeChecked();
      await fresh.close();
    } finally {
      // 他のテストに影響しないよう、既定に戻す
      await card.getByRole("button", { name: "変更" }).click();
      await card.getByLabel("出力する版（既定）").selectOption("gtfs_jp_4");
      await card.getByRole("button", { name: "保存" }).click();
      await expect(card.getByText("GTFS-JP 第4.0版", { exact: true }).last()).toBeVisible();
    }
  });
});

test.describe("閲覧者", () => {
  test.use({ storageState: authFile("viewer") });

  test("「変更」は押せず、理由が出る", async ({ page }) => {
    await page.goto(await e2eDatasetPath(page));
    const card = page.locator("section", { has: page.getByRole("heading", { name: "仕様の版" }) });
    const change = card.getByRole("button", { name: "変更" });
    await expect(change).toBeDisabled();
    await expect(change).toHaveAttribute("title", /Project の編集者以上/);
  });
});
