import { expect, test, type Page } from "@playwright/test";

/**
 * 主要経路の煙テスト: トップ → ログイン → プロジェクト一覧 → 詳細 → ログアウト。
 *
 * 前提（CI の compose ジョブが用意する）:
 *   - 初期 admin（E2E_USERNAME / E2E_PASSWORD）
 *   - `python -m app.seed.sample` のサンプル Project（サンプル事業者A / B）
 */
const USERNAME = process.env.E2E_USERNAME ?? "admin";
const PASSWORD = process.env.E2E_PASSWORD ?? "ci-admin-password-1234";

async function login(page: Page, password = PASSWORD): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("ユーザー名またはメールアドレス").fill(USERNAME);
  await page.getByLabel("パスワード", { exact: true }).fill(password);
  await page.getByRole("button", { name: "ログイン", exact: true }).click();
}

test("トップページからログイン画面へ進める", async ({ page }) => {
  await page.goto("/");
  // トップページも他の画面と同じ製品名で名乗る（以前は別の名前だった）
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("GTFS WEB Editor");

  await page.goto("/login");
  await expect(page.getByLabel("ユーザー名またはメールアドレス")).toBeVisible();
});

test("誤ったパスワードではログインできず、理由が表示される", async ({ page }) => {
  await login(page, "wrong-password-for-e2e");

  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page).toHaveURL(/\/login$/);
});

test("ログインしてプロジェクト一覧から詳細へ進み、ログアウトできる", async ({ page }) => {
  await login(page);

  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "プロジェクト", level: 1 })).toBeVisible();

  const project = page.getByRole("link", { name: "サンプル事業者A", exact: true });
  await expect(project).toBeVisible();
  await project.click();
  await expect(page).toHaveURL(/\/projects\/\d+$/);
  await expect(page.getByText("サンプル事業者A").first()).toBeVisible();

  await page.getByRole("button", { name: USERNAME }).click();
  await page.getByRole("button", { name: "ログアウト" }).click();
  await expect(page).toHaveURL(/\/login$/);

  // セッションが本当に切れていること（戻っても保護画面を見せない）
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login$/);
});
