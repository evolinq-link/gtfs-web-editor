import { expect, test, type APIResponse, type Page } from "@playwright/test";

import { authFile, csrfHeaders, e2eProjectId, requireRoles } from "./roles";

/**
 * 「GTFS を一から作る」流れ（M11）。取り込む GTFS が無い事業者が、空の Dataset から
 * 第4.0版で提出できる形（品質チェック ERROR 0）まで作り、ZIP で出力できること。
 *
 * **各段の代表 1 行は画面から、残りは API で作る。** 全部を画面で操作すると
 * 地図での位置指定などで脆くなり、時間もかかる（CI の目安 2 分）。画面の入口
 * （ウィザード・表の「+ 新規」）が通ることと、作ったものが提出できる形に
 * なることの両方を確かめる。
 */
requireRoles();
test.use({ storageState: authFile("owner") });
test.setTimeout(120_000);

type Json = Record<string, unknown>;

async function ok(response: APIResponse, what: string): Promise<Json> {
  expect(response.ok(), `${what}: ${response.status()} ${await response.text()}`).toBe(true);
  return (await response.json()) as Json;
}

function api(page: Page, datasetId: number) {
  const base = `/api/datasets/${datasetId}`;
  return {
    async create(resource: string, data: Json): Promise<Json> {
      return ok(
        await page.request.post(`${base}/${resource}`, { headers: await csrfHeaders(page), data }),
        `${resource} を作成`,
      );
    },
    async put(path: string, data: Json): Promise<Json> {
      return ok(
        await page.request.put(`${base}/${path}`, { headers: await csrfHeaders(page), data }),
        `${path} を更新`,
      );
    },
    async post(path: string, data: Json = {}): Promise<Json> {
      return ok(
        await page.request.post(`${base}/${path}`, { headers: await csrfHeaders(page), data }),
        `${path} を実行`,
      );
    },
    async get(path: string): Promise<Json> {
      return ok(await page.request.get(`${base}/${path}`), `${path} を取得`);
    },
  };
}

async function waitJob(page: Page, jobId: number): Promise<Json> {
  for (let i = 0; i < 120; i++) {
    const job = await ok(await page.request.get(`/api/jobs/${jobId}`), "Job を取得");
    if (job.status === "completed") return job;
    if (job.status === "failed" || job.status === "canceled") {
      throw new Error(`Job ${jobId} が ${String(job.status)}: ${String(job.error_message)}`);
    }
    await page.waitForTimeout(1000);
  }
  throw new Error(`Job ${jobId} が終わりません`);
}

test("空の Dataset から作り、品質チェック ERROR 0 で出力できる", async ({ page }) => {
  const projectId = await e2eProjectId(page);
  const name = `一から作る ${Date.now()}`;

  // --- 1. ウィザードで空の Dataset を作る（画面）-------------------------------
  await page.goto(`/new?project=${projectId}`);
  await page.getByRole("button", { name: "次へ" }).click();
  await page.locator("main input[type=text], main input:not([type])").first().fill(name);
  await page.getByRole("button", { name: "作成して次へ" }).click();
  await page.getByRole("button", { name: "取り込まずに、この Dataset を開く" }).click();
  await expect(page).toHaveURL(/\/datasets\/\d+/);
  const datasetId = Number(/\/datasets\/(\d+)/.exec(page.url())?.[1]);
  const ds = api(page, datasetId);

  // --- 2. 事業者（画面の「+ 新規」から 1 行）----------------------------------
  await page.goto(`/datasets/${datasetId}/tables/agency`);
  await page.getByRole("button", { name: "+ 新規" }).click();
  await page.getByLabel("事業者 ID", { exact: true }).fill("A1");
  await page.getByLabel("事業者名", { exact: true }).fill("一から交通");
  await page.getByLabel("事業者 URL", { exact: true }).fill("https://example.jp/");
  await page.getByRole("button", { name: "作成", exact: true }).last().click();
  await expect(page.locator("tbody")).toContainText("一から交通");

  const agencies = (await ds.get("agency")) as { items: { pk: number }[] };
  expect(agencies.items, "画面で作った事業者が 1 件あること").toHaveLength(1);
  const agencyPk = agencies.items[0].pk;

  // --- 3. 残りは API で ------------------------------------------------------
  const service = await ds.create("services", { service_id: "WD" });
  await ds.put(`services/${String(service.pk)}/calendar`, {
    version: service.version,
    monday: 1,
    tuesday: 1,
    wednesday: 1,
    thursday: 1,
    friday: 1,
    start_date: "20260401",
    end_date: "20270331",
  });

  const stopA = await ds.create("stops", {
    stop_id: "S1",
    stop_name: "駅前",
    stop_lat: 36.7,
    stop_lon: 137.21,
    location_type: 0,
  });
  const stopB = await ds.create("stops", {
    stop_id: "S2",
    stop_name: "市役所",
    stop_lat: 36.69,
    stop_lon: 137.22,
    location_type: 0,
  });

  const route = await ds.create("routes", {
    route_id: "R1",
    agency_id_pk: agencyPk,
    route_long_name: "駅前線",
    route_type: 3,
  });
  const trip = await ds.create("trips", {
    trip_id: "T1",
    route_id_pk: route.pk,
    service_id_pk: service.pk,
  });
  await ds.put(`trips/${String(trip.pk)}/stop-times`, {
    version: trip.version,
    stop_times: [
      { stop_pk: stopA.pk, arrival_time: "07:00:00", departure_time: "07:00:00" },
      { stop_pk: stopB.pk, arrival_time: "07:10:00", departure_time: "07:10:00" },
    ],
  });

  await ds.create("feed-info", {
    feed_publisher_name: "一から交通",
    feed_publisher_url: "https://example.jp/",
    feed_lang: "ja",
    feed_start_date: "20260401",
    feed_end_date: "20270331",
    feed_version: "2026.04",
  });
  await ds.create("fare-attributes", {
    fare_id: "F1",
    price: 200,
    currency_type: "JPY",
    payment_method: 0,
    transfers: 0,
    agency_id_pk: agencyPk,
  });
  for (const [stopName, reading] of [
    ["駅前", "えきまえ"],
    ["市役所", "しやくしょ"],
  ] as const) {
    await ds.create("translations", {
      table_name: "stops",
      field_name: "stop_name",
      language: "ja-Hrkt",
      translation: reading,
      field_value: stopName,
    });
  }

  // --- 4. 品質チェック ---------------------------------------------------------
  const run = await ds.post("validation/runs");
  await waitJob(page, Number(run.job_id));
  const latest = await ds.get("validation/latest");
  const issues = await ds.get(`validation/runs/${String(latest.id)}/issues?severity=ERROR&page_size=50`);
  expect(latest.error_count, JSON.stringify(issues).slice(0, 3000)).toBe(0);

  // --- 5. 出力（画面から）-------------------------------------------------------
  await page.goto(`/datasets/${datasetId}/export`);
  await page.getByRole("button", { name: "出力する" }).click();
  await expect(page.getByText("出力しました", { exact: true })).toBeVisible({ timeout: 60_000 });
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "ダウンロード" }).first().click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/\.zip$/);

  // 第4.0版で必須のファイルがそろっている（出力の履歴にファイルごとの行数が残る）
  const exports = (await (
    await page.request.get(`/api/datasets/${datasetId}/exports`)
  ).json()) as { file_counts: Record<string, number> }[];
  for (const required of [
    "agency.txt",
    "feed_info.txt",
    "stops.txt",
    "routes.txt",
    "trips.txt",
    "stop_times.txt",
    "calendar.txt",
    "fare_attributes.txt",
    "translations.txt",
  ]) {
    expect(exports[0]?.file_counts[required], required).toBeGreaterThan(0);
  }

  // 作った Dataset は消す（繰り返し流しても一覧に溜めない）
  const dataset = await ds.get("");
  const removed = await page.request.delete(
    `/api/datasets/${datasetId}?version=${String(dataset.version)}`,
    { headers: await csrfHeaders(page) },
  );
  expect(removed.ok(), await removed.text()).toBe(true);
});
