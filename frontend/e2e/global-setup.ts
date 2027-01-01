import { mkdirSync } from "node:fs";
import path from "node:path";

import { request, type FullConfig } from "@playwright/test";

import { AUTH_DIR, ROLE_USERS, rolePassword, type Role } from "./roles";

/**
 * 役割ごとのログイン状態（Cookie）を用意する。
 *
 * 利用者とデータは `python -m app.seed.e2e` が作る（CI の compose ジョブで実行）。
 * 各テストは `test.use({ storageState: authFile("viewer") })` で役割を選ぶ。
 * 画面からログインし直さないので速く、ログイン画面の不調に巻き込まれない。
 *
 * `E2E_ROLE_PASSWORD` が無い環境（admin だけで動かす手元の確認など）では
 * 何もしない。役割を使うテストはそのとき skip する（`roles.ts`）。
 */
export default async function globalSetup(config: FullConfig): Promise<void> {
  const password = rolePassword();
  if (!password) return;

  const baseURL = config.projects[0]?.use.baseURL ?? "http://127.0.0.1:5173";
  mkdirSync(AUTH_DIR, { recursive: true });

  for (const role of Object.keys(ROLE_USERS) as Role[]) {
    const context = await request.newContext({ baseURL });
    const response = await context.post("/api/auth/login", {
      data: { username: ROLE_USERS[role], password },
    });
    if (!response.ok()) {
      throw new Error(`${ROLE_USERS[role]} でログインできません: ${response.status()} ${await response.text()}`);
    }
    await context.storageState({ path: path.join(AUTH_DIR, `${role}.json`) });
    await context.dispose();
  }
}
