import { expect, request, test, type APIRequestContext, type Page } from "@playwright/test";

import { authFile, csrfHeaders, requireRoles, ROLE_USERS } from "./roles";

/**
 * ユーザー管理（S-18）。管理者だけが開く画面。
 *
 * - 自分の行は権限の変更・無効化・強制ログアウトを押せない（押すと 403 だった）
 * - 再有効化・パスワード再設定・強制ログアウトが画面からできる（API はあったが入口が無かった）
 */
requireRoles();
test.use({ storageState: authFile("admin") });

const BASE_URL = process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173";

function row(page: Page, username: string) {
  return page.getByRole("row").filter({ has: page.getByRole("cell", { name: username, exact: true }) });
}

async function openUsers(page: Page, username: string): Promise<void> {
  await page.goto(`/admin/users?q=${encodeURIComponent(username)}`);
  await expect(row(page, username)).toBeVisible();
}

async function loginAs(username: string, password: string): Promise<APIRequestContext> {
  const context = await request.newContext({ baseURL: BASE_URL });
  const response = await context.post("/api/auth/login", { data: { username, password } });
  expect(response.ok(), `${username} でログインできること`).toBe(true);
  return context;
}

test("自分の行では権限の変更・無効化・強制ログアウトを押せない", async ({ page }) => {
  await openUsers(page, ROLE_USERS.admin);
  const self = row(page, ROLE_USERS.admin);
  await expect(self.getByRole("combobox")).toBeDisabled();
  await expect(self.getByRole("button", { name: "無効化" })).toBeDisabled();
  await expect(self.getByRole("button", { name: "ログアウトさせる" })).toBeDisabled();
});

test("パスワード再設定・強制ログアウト・無効化と再有効化", async ({ page }) => {
  const username = `e2e-target-${Date.now()}`;
  const firstPassword = "first-password-1234";
  await page.goto("/admin/users");
  const created = await page.request.post("/api/users", {
    headers: await csrfHeaders(page),
    data: { username, email: `${username}@example.jp`, password: firstPassword, role: "viewer" },
  });
  expect(created.ok(), await created.text()).toBe(true);
  const userId = ((await created.json()) as { id: number }).id;

  await openUsers(page, username);
  const target = row(page, username);

  // 弱いパスワードは送信不可で、理由が表示される
  await target.getByRole("button", { name: "パスワード再設定" }).click();
  await page.getByLabel("新しいパスワード").fill("short");
  const resetButton = page.getByRole("button", { name: "再設定する" });
  await expect(resetButton).toBeDisabled();
  await expect(page.getByText("パスワードは 12 文字以上で入力してください。")).toBeVisible();

  // 12 文字以上なら再設定でき、新しいパスワードでログインできる
  const newPassword = "second-password-5678";
  await page.getByLabel("新しいパスワード").fill(newPassword);
  await expect(resetButton).toBeEnabled();
  await resetButton.click();
  await expect(page.getByText("パスワードを再設定しました")).toBeVisible();
  const session = await loginAs(username, newPassword);

  // 強制ログアウト: 有効なセッションが 0 件になり、そのセッションは使えなくなる
  await target.getByRole("button", { name: "ログアウトさせる" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "ログアウトさせる" }).click();
  await expect(page.getByText("セッションを終了しました")).toBeVisible();
  const sessions = await page.request.get(`/api/users/${userId}/sessions`);
  expect(await sessions.json()).toEqual([]);
  expect((await session.get("/api/auth/me")).status()).toBe(401);
  await session.dispose();

  // 無効化 → 有効に戻す。戻すと権限の選択も再び使える
  await target.getByRole("button", { name: "無効化" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "無効化" }).click();
  await expect(target.getByText("無効", { exact: true })).toBeVisible();
  await expect(target.getByRole("combobox")).toBeDisabled();

  await target.getByRole("button", { name: "有効に戻す" }).click();
  await expect(target.getByText("有効", { exact: true })).toBeVisible();
  await expect(target.getByRole("combobox")).toBeEnabled();
});
