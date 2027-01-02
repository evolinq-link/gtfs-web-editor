import { expect, test, type APIResponse, type Page } from "@playwright/test";

import { authFile, csrfHeaders, e2eDatasetPath, requireRoles } from "./roles";

/**
 * 受入条件 AC-14: 形状（Shape）の点列を画面で編集・保存できる。既定では新しい形状を
 * 作り、対象の便だけを差し替える。経路探索が未構成でも手動の編集はすべて使える。
 *
 * CI の compose は経路探索を構成しない（`routing_engine: not_configured`）。
 */
requireRoles();
test.use({ storageState: authFile("editor") });
test.setTimeout(60_000);

interface Row {
  pk: number;
  version: number;
  [key: string]: unknown;
}
interface Point {
  shape_pt_lat: number;
  shape_pt_lon: number;
}

/** 1x1 の透明な PNG。外部の地図タイルに依存させない。 */
const TILE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

async function ok<T>(response: APIResponse): Promise<T> {
  expect(response.ok(), `${response.url()}: ${response.status()} ${await response.text()}`).toBe(
    true,
  );
  return (await response.json()) as T;
}

async function rows(page: Page, base: string, table: string): Promise<Row[]> {
  return (await ok<{ items: Row[] }>(await page.request.get(`${base}/${table}?page_size=200`)))
    .items;
}

async function find(page: Page, base: string, table: string, key: string, id: string) {
  const row = (await rows(page, base, table)).find((item) => item[key] === id);
  if (!row) throw new Error(`${table} に ${id} がありません`);
  return row;
}

async function points(page: Page, base: string, shapePk: number): Promise<Point[]> {
  return (await ok<{ items: Point[] }>(await page.request.get(`${base}/shapes/${shapePk}/points`)))
    .items;
}

/** 便が今どの形状を使っているか。 */
async function shapeOf(page: Page, base: string, tripId: string): Promise<{ pk: number }> {
  return (await find(page, base, "trips", "trip_id", tripId)).shape_id as { pk: number };
}

test("AC-14: 形状を画面で編集し、選んだ便だけに保存できる", async ({ page }) => {
  await page.route(/cyberjapandata\.gsi\.go\.jp|tile\.openstreetmap\.org/, (route) =>
    route.fulfill({ contentType: "image/png", body: TILE }),
  );
  const datasetPath = await e2eDatasetPath(page);
  const base = `/api${datasetPath}`;
  const original = await find(page, base, "shapes", "shape_id", "SHP1");
  const trip = await find(page, base, "trips", "trip_id", "T1");
  const before = await points(page, base, original.pk);
  const newShapeId = `AC14-${Date.now()}`;

  const count = (n: number) => page.getByText(new RegExp(`^${n} 点 / 約`));
  const mode = (name: string) => page.getByRole("button", { name, exact: true }).click();

  try {
    await page.goto(`${datasetPath}/shapes/${original.pk}?trip_pk=${trip.pk}`);
    await expect(count(before.length)).toBeVisible();
    await expect(page.getByText("2 便", { exact: true }).first()).toBeVisible();
    const save = page.getByRole("button", { name: "保存…" });
    await expect(save).toBeDisabled();

    // 地図をクリックして終点の後ろに足し、取り消し・やり直しができる
    const map = await page.locator(".leaflet-container").boundingBox();
    if (!map) throw new Error("地図が表示されていません");
    const from = { x: map.x + map.width * 0.8, y: map.y + map.height * 0.25 };
    await mode("末尾に追加");
    await page.mouse.click(from.x, from.y);
    await expect(count(before.length + 1)).toBeVisible();
    await page.getByRole("button", { name: /取り消し/ }).click();
    await expect(count(before.length)).toBeVisible();
    await page.getByRole("button", { name: /やり直し/ }).click();
    await expect(count(before.length + 1)).toBeVisible();

    // 足した点をドラッグで動かす。点の数は変わらず、座標が変わる
    await mode("移動");
    const latitude = page.getByRole("textbox", { name: "緯度" });
    await page.mouse.click(from.x, from.y);
    await expect(latitude).toBeVisible();
    const clicked = await latitude.inputValue();
    await page.mouse.move(from.x, from.y);
    await page.mouse.down();
    await page.mouse.move(from.x - 60, from.y + 60, { steps: 8 });
    await page.mouse.up();
    await expect(latitude).not.toHaveValue(clicked);
    await expect(count(before.length + 1)).toBeVisible();

    // 緯度経度を数値で指定する
    await latitude.fill("35.692000");
    await latitude.press("Enter");
    const longitude = page.getByRole("textbox", { name: "経度" });
    await longitude.fill("139.777000");
    await longitude.press("Enter");

    // 保存するまでサーバーの点列は変わらない
    expect(await points(page, base, original.pk)).toEqual(before);

    // 既定は「新しい形状を作る」で、開いた便だけが対象になる
    await save.click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("radio", { name: /新しい形状を作る/ })).toBeChecked();
    await expect(dialog.getByRole("combobox")).toHaveValue(String(trip.pk));
    await dialog.getByRole("textbox").fill(newShapeId);
    await dialog.getByRole("button", { name: "新しい形状として保存" }).click();
    await expect(page.getByText(`新しい形状 ${newShapeId} を作成し`)).toBeVisible();

    // T1 だけが新しい形状になり、T2 と元の形状は変わらない
    const created = await find(page, base, "shapes", "shape_id", newShapeId);
    expect((await shapeOf(page, base, "T1")).pk).toBe(created.pk);
    expect((await shapeOf(page, base, "T2")).pk).toBe(original.pk);
    expect(await points(page, base, original.pk)).toEqual(before);
    const saved = await points(page, base, created.pk);
    expect(saved).toHaveLength(before.length + 1);
    expect(saved.at(-1)?.shape_pt_lat).toBeCloseTo(35.692, 6);
    expect(saved.at(-1)?.shape_pt_lon).toBeCloseTo(139.777, 6);

    // 保存した形状を開き直し、点を消して上書きできる
    await page.goto(`${datasetPath}/shapes/${created.pk}`);
    await expect(count(saved.length)).toBeVisible();
    const mapAfterReload = await page.locator(".leaflet-container").boundingBox();
    if (!mapAfterReload) throw new Error("地図が表示されていません");
    await mode("削除");
    await page.mouse.click(mapAfterReload.x + 80, mapAfterReload.y + mapAfterReload.height - 80);
    await expect(count(saved.length - 1)).toBeVisible();
    await save.click();
    await dialog.getByRole("radio", { name: /この形状を上書きする/ }).check();
    await dialog.getByRole("button", { name: /上書き/ }).click();
    await expect(page.getByText(`形状 ${newShapeId} を上書きしました`)).toBeVisible();
    expect(await points(page, base, created.pk)).toHaveLength(saved.length - 1);
  } finally {
    // 共有の E2E Dataset を元に戻す（T1 を SHP1 へ、作った形状は削除）
    const headers = await csrfHeaders(page);
    const current = await find(page, base, "trips", "trip_id", "T1");
    if ((current.shape_id as { pk: number }).pk !== original.pk) {
      await ok(
        await page.request.patch(`${base}/trips/${current.pk}`, {
          headers,
          data: { version: current.version, shape_id_pk: original.pk },
        }),
      );
    }
    const leftover = (await rows(page, base, "shapes")).find(
      (item) => item.shape_id === newShapeId,
    );
    if (leftover) {
      await ok(
        await page.request.delete(
          `${base}/shapes/${leftover.pk}?version=${leftover.version}`,
          { headers },
        ),
      );
    }
  }
});
