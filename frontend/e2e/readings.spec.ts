import { expect, test, type APIResponse, type Page } from "@playwright/test";

import { authFile, csrfHeaders, e2eDatasetPath, requireRoles } from "./roles";

/**
 * 受入条件 A-3: GUI で停留所名の読み仮名を編集し、ja-Hrkt 欠落の ERROR を解消できる。
 *
 * 読み仮名が無い停留所を API で 1 件作り、画面（/readings）の入力欄で保存したあと、
 * 画面の「再検証する」から Validation を実行し、ERROR が消えることを確認する。
 */
requireRoles();
test.use({ storageState: authFile("editor") });
test.setTimeout(120_000);

type Json = Record<string, unknown>;

async function ok(response: APIResponse, what: string): Promise<Json> {
  expect(response.ok(), `${what}: ${response.status()} ${await response.text()}`).toBe(true);
  return (await response.json()) as Json;
}

async function waitJob(page: Page, jobId: number): Promise<Json> {
  for (let i = 0; i < 120; i++) {
    const job = await ok(await page.request.get(`/api/jobs/${jobId}`), "Job 取得");
    if (job.status === "completed") return job;
    if (job.status === "failed" || job.status === "canceled") {
      throw new Error(`Job ${jobId} が ${String(job.status)}: ${String(job.error_message)}`);
    }
    await page.waitForTimeout(500);
  }
  throw new Error(`Job ${jobId} が完了しません`);
}

test("A-3: GUI で読み仮名を編集すると ja-Hrkt 欠落 ERROR が解消する", async ({ page }) => {
  const datasetPath = await e2eDatasetPath(page);
  const base = `/api${datasetPath}`;
  const csrf = await csrfHeaders(page);

  // 比較のため、編集前の状態で一度 Validation を実行する
  const run0 = await ok(
    await page.request.post(`${base}/validation/runs`, { headers: csrf, data: {} }),
    "基準 Validation 実行",
  );
  await waitJob(page, Number(run0.job_id));
  const baseline = await ok(
    await page.request.get(`${base}/validation/latest`),
    "基準 Validation 取得",
  );
  const baselineErrors = Number(baseline.error_count);

  const suffix = Date.now();
  const stopId = `A3-${suffix}`;
  const stopName = `A3未読駅${suffix}`;
  const created = await ok(
    await page.request.post(`${base}/stops`, {
      headers: csrf,
      data: {
        stop_id: stopId,
        stop_name: stopName,
        stop_lat: 36.7,
        stop_lon: 137.21,
        location_type: 0,
      },
    }),
    "読仮名なし停留所の作成",
  );
  const pk = Number(created.pk);

  try {
    const run1 = await ok(
      await page.request.post(`${base}/validation/runs`, { headers: csrf, data: {} }),
      "欠落 ERROR 確認用 Validation 実行",
    );
    await waitJob(page, Number(run1.job_id));
    const latest1 = await ok(
      await page.request.get(`${base}/validation/latest`),
      "欠落 ERROR 確認用 Validation 取得",
    );
    expect(Number(latest1.error_count)).toBeGreaterThan(baselineErrors);
    const issues1 = (await ok(
      await page.request.get(
        `${base}/validation/runs/${String(latest1.id)}/issues?severity=ERROR&page_size=200`,
      ),
      "欠落 ERROR 一覧の取得",
    )) as { items?: { code: string; entity_gtfs_id?: string | null; message?: string }[] };
    expect(
      (issues1.items ?? []).some(
        (issue) =>
          issue.code === "JP_MISSING_STOP_NAME_READING" &&
          (issue.entity_gtfs_id === stopId || issue.message?.includes(stopId)),
      ),
      "新規停留所の読み仮名欠落が ERROR として出ること",
    ).toBe(true);

    // GUI で読み仮名を入力して保存する
    await page.goto(`${datasetPath}/readings?table=stops&field=stop_name`);
    const row = page.getByRole("row").filter({ hasText: stopId });
    await expect(row).toBeVisible();
    const input = row.getByRole("textbox");
    await input.fill("みよみてすと");
    await input.press("Enter");
    await expect(page.getByRole("row").filter({ hasText: stopId })).toHaveCount(0, {
      timeout: 20_000,
    });

    // 画面の再検証ボタンから Validation を回し、ERROR が解消したことを確認する
    await page.getByRole("button", { name: "再検証する" }).click();
    await expect
      .poll(
        async () => {
          const response = await page.request.get(`${base}/validation/latest`);
          if (!response.ok()) return -1;
          const latest = (await response.json()) as { id?: number; error_count?: number };
          if (latest.id === latest1.id) return -1;
          return Number(latest.error_count);
        },
        { timeout: 60_000, intervals: [500, 1000, 2000] },
      )
      .toBeLessThanOrEqual(baselineErrors);
  } finally {
    // 共有 E2E Dataset を汚さないよう、作成した読み仮名と停留所を片付ける
    const latestCsrf = await csrfHeaders(page);
    await page.request.delete(
      `${base}/readings?table=stops&field=stop_name&record_pk=${pk}&language=ja-Hrkt`,
      { headers: latestCsrf },
    );
    const stopResponse = await page.request.get(`${base}/stops/${pk}`);
    if (stopResponse.ok()) {
      const stop = (await stopResponse.json()) as { version?: number };
      await page.request.delete(`${base}/stops/${pk}?version=${String(stop.version ?? 0)}`, {
        headers: latestCsrf,
      });
    }
  }
});
