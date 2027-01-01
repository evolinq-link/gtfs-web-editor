import { defineConfig, devices } from "@playwright/test";

/**
 * 画面の結合テスト（E2E）。起動済みのスタック（docker compose）に対して走らせる。
 * CI では compose ジョブが初期 admin とサンプルデータを作った後に実行する。
 *
 * 再試行はしない（retries: 0）。不安定さを再試行で隠すと、壊れていることに
 * 気づけない。
 */
export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  timeout: 30_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  // **1 つずつ流す。** 役割別のテストは同じ Project・Dataset に書き込む（監査ログの
  // 先頭行を確かめるテストは、他のテストの書き込みと競合する）。並列にすると
  // 開発サーバとWorkerにも負荷が集中し、表示待ちが時間切れになる。
  workers: 1,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173",
    locale: "ja-JP",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
