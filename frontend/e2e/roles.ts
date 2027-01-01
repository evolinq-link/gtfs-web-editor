import path from "node:path";

import { test, type Page } from "@playwright/test";

/**
 * `app.seed.e2e` が作る利用者。`admin` はシステム管理者、それ以外は
 * Project「E2E 事業者」内の役割（グローバルな権限は閲覧者）。
 */
export const ROLE_USERS = {
  admin: "e2e-admin",
  owner: "e2e-owner",
  editor: "e2e-editor",
  viewer: "e2e-viewer",
} as const;

export type Role = keyof typeof ROLE_USERS;

export const E2E_PROJECT = "E2E 事業者";
export const E2E_DATASET = "E2E データ";

export const AUTH_DIR = path.join(import.meta.dirname, ".auth");

export function rolePassword(): string {
  return process.env.E2E_ROLE_PASSWORD ?? "";
}

export function authFile(role: Role): string {
  return path.join(AUTH_DIR, `${role}.json`);
}

/** 役割のログイン状態が無い環境では、そのテストを skip する。 */
export function requireRoles(): void {
  test.skip(!rolePassword(), "E2E_ROLE_PASSWORD が無いため役割別のテストは行いません");
}

/** 「E2E 事業者」の Project id（API で引く。Seed のたびに変わるため）。 */
export async function e2eProjectId(page: Page): Promise<number> {
  const projects = (await (await page.request.get("/api/projects?page_size=100")).json()) as {
    items: { id: number; name: string }[];
  };
  const project = projects.items.find((item) => item.name === E2E_PROJECT);
  if (!project) throw new Error(`${E2E_PROJECT} が見えません`);
  return project.id;
}

/** 「E2E データ」の Dataset のパス（id は API で引く。Seed のたびに変わるため）。 */
export async function e2eDatasetPath(page: Page): Promise<string> {
  const project = { id: await e2eProjectId(page) };
  const datasets = (await (
    await page.request.get(`/api/datasets?project_id=${project.id}`)
  ).json()) as { items: { id: number; name: string }[] };
  const dataset = datasets.items.find((item) => item.name === E2E_DATASET);
  if (!dataset) throw new Error(`${E2E_DATASET} が見えません`);
  return `/datasets/${dataset.id}`;
}

/** 状態を変える API 呼び出しに付ける CSRF ヘッダ（ログイン時の Cookie から）。 */
export async function csrfHeaders(page: Page): Promise<Record<string, string>> {
  const cookies = await page.context().cookies();
  return { "X-CSRF-Token": cookies.find((cookie) => cookie.name === "gtfs_csrf")?.value ?? "" };
}
