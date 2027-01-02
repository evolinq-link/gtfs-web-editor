/**
 * 停留所(stops)の表形式入力で使う純粋な計算。
 *
 * 画面の表から API へ送る形・貼り付けられた TSV の分解・自動設定値の
 * 表示をここに置き、コンポーネントのテストで壊れていないか確かめる。
 */

export interface StopTableOption {
  value: number;
  label: string;
}

export interface StopsTableColumn {
  name: string;
  label: string;
  placeholder: string;
  required?: boolean;
  minWidth: string;
  options?: readonly StopTableOption[];
  /** 新しい行でサーバが自動設定する値がある列（location_type）。 */
  autoSuggestion?: boolean;
}

export const LOCATION_TYPE_OPTIONS: readonly StopTableOption[] = [
  { value: 0, label: "0: 停留所・のりば" },
  { value: 1, label: "1: 停留所グループ（駅）" },
  { value: 2, label: "2: 出入口" },
  { value: 3, label: "3: 一般の乗降地点" },
  { value: 4, label: "4: 乗換地点" },
];

export const STOP_ACCESS_OPTIONS: readonly StopTableOption[] = [
  { value: 0, label: "0: 駅の出入口・通路を経由" },
  { value: 1, label: "1: 道路から直接アクセス" },
];

export const STOPS_TABLE_COLUMNS: StopsTableColumn[] = [
  {
    name: "stop_name",
    label: "停留所名",
    placeholder: "例: 駅前",
    required: true,
    minWidth: "min-w-44",
  },
  { name: "stop_id", label: "stop_id", placeholder: "自動", minWidth: "min-w-24" },
  { name: "stop_code", label: "stop_code", placeholder: "自動", minWidth: "min-w-24" },
  { name: "stop_lat", label: "緯度", placeholder: "例: 36.7", minWidth: "min-w-28" },
  { name: "stop_lon", label: "経度", placeholder: "例: 137.2", minWidth: "min-w-28" },
  {
    name: "location_type",
    label: "種別",
    placeholder: "自動 (0)",
    minWidth: "min-w-52",
    options: LOCATION_TYPE_OPTIONS,
    autoSuggestion: true,
  },
  { name: "platform_code", label: "platform_code", placeholder: "任意", minWidth: "min-w-28" },
  {
    name: "parent_station",
    label: "parent_station",
    placeholder: "親の stop_id",
    minWidth: "min-w-32",
  },
  { name: "zone_id", label: "zone_id", placeholder: "任意", minWidth: "min-w-24" },
  { name: "stop_desc", label: "stop_desc", placeholder: "任意", minWidth: "min-w-40" },
  { name: "tts_stop_name", label: "読み上げ名", placeholder: "任意", minWidth: "min-w-40" },
  { name: "stop_url", label: "URL", placeholder: "任意", minWidth: "min-w-40" },
  { name: "stop_timezone", label: "タイムゾーン", placeholder: "例: Asia/Tokyo", minWidth: "min-w-36" },
  { name: "wheelchair_boarding", label: "車いす乗降", placeholder: "0・1・2", minWidth: "min-w-28" },
  { name: "level_id", label: "階層ID", placeholder: "任意", minWidth: "min-w-28" },
  {
    name: "stop_access",
    label: "アクセス",
    placeholder: "未設定",
    minWidth: "min-w-52",
    options: STOP_ACCESS_OPTIONS,
  },
];

export interface StopsTableRow {
  key: number;
  values: Record<string, string>;
  original?: { pk: number; version: number; values: Record<string, string> };
}

export function existingStopsRow(
  key: number,
  row: Record<string, unknown> & { pk: number; version: number },
): StopsTableRow {
  const values = Object.fromEntries(
    STOPS_TABLE_COLUMNS.map(({ name }) => [name, previewValueText(row[name])]),
  );
  return { key, values, original: { pk: row.pk, version: row.version, values } };
}

export interface StopsTablePreviewItem {
  row: number;
  action: "create" | "update" | "error" | null;
  pk?: number | null;
  stop_id: string | null;
  stop_name: string | null;
  version?: number | null;
  values: Record<string, unknown>;
  errors: string[];
}

export interface StopsTableResult {
  rows: number;
  created: number;
  updated: number;
  errors: { row: number; message: string }[];
  items: StopsTablePreviewItem[];
}

/** 行の座標。片方でも空・数値でない・範囲外なら「未指定」（null）として扱う。 */
export function stopsRowLatLon(
  values: Record<string, unknown>,
): { lat: number; lon: number } | null {
  const latText = previewValueText(values.stop_lat).trim();
  const lonText = previewValueText(values.stop_lon).trim();
  if (latText === "" || lonText === "") return null;
  const lat = Number(latText);
  const lon = Number(lonText);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
  if (Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
  return { lat, lon };
}

export function emptyStopsRow(key: number): StopsTableRow {
  return { key, values: {} };
}

export function isRowEmpty(row: StopsTableRow): boolean {
  return STOPS_TABLE_COLUMNS.every((column) => (row.values[column.name] ?? "").trim() === "");
}

export function activeStopsRows(rows: StopsTableRow[]): StopsTableRow[] {
  return rows.filter((row) => {
    const original = row.original;
    return original
      ? STOPS_TABLE_COLUMNS.some(({ name }) => hasCellChange(row, name, original.values[name] ?? ""))
      : !isRowEmpty(row);
  });
}

function hasCellChange(row: StopsTableRow, name: string, original: string): boolean {
  const value = row.values[name] ?? "";
  return name !== "stop_id" && value !== original && value.trim() !== original;
}

/** 既存行では変更列と取得時の版だけを送る。 */
export function buildStopsRequestRows(
  rows: StopsTableRow[],
): Record<string, string | number | null>[] {
  return activeStopsRows(rows).map((row) => {
    const out: Record<string, string | number | null> = {};
    if (row.original) {
      out._pk = row.original.pk;
      out._version = row.original.version;
      out.stop_id = row.original.values.stop_id ?? "";
    }
    for (const column of STOPS_TABLE_COLUMNS) {
      const value = (row.values[column.name] ?? "").trim();
      if (row.original) {
        if (hasCellChange(row, column.name, row.original.values[column.name] ?? "")) {
          out[column.name] = value || null;
        }
      } else if (value !== "") out[column.name] = value;
    }
    return out;
  });
}

/** プレビュー結果の値を画面に出す文字列にする。 */
export function previewValueText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    for (const key of ["stop_id", "level_id", "name", "pk"]) {
      if (typeof record[key] === "string" || typeof record[key] === "number") {
        return String(record[key]);
      }
    }
  }
  return "";
}

/**
 * クリップボードのタブ区切り・改行区切りを表にする。
 *
 * Excel やスプレッドシートからの貼り付けを想定する。末尾の空行は落とす。
 */
export function parseClipboardTable(text: string): string[][] {
  const normalized = text.replace(/\r\n?/g, "\n");
  if (normalized === "") return [];
  const rows: string[][] = [[""]];
  let quoted = false;
  let atStart = true;
  for (let index = 0; index < normalized.length; index += 1) {
    const char = normalized.charAt(index);
    const row = rows[rows.length - 1]!;
    const cell = row.length - 1;
    if (quoted && char === '"') {
      if (normalized.charAt(index + 1) === '"') {
        row[cell] += '"';
        index += 1;
      } else quoted = false;
    } else if (atStart && char === '"') {
      quoted = true;
      atStart = false;
    } else if (!quoted && (char === "\t" || char === "\n")) {
      if (char === "\t") row.push("");
      else rows.push([""]);
      atStart = true;
    } else {
      row[cell] += char;
      atStart = false;
    }
  }
  while (rows.length && rows.at(-1)?.every((cell) => cell === "")) rows.pop();
  return rows;
}

/**
 * 貼り付け内容を開始セルから表へ反映し、必要なら行を増やす。
 *
 * `nextKey` は行を増やすたびに呼ぶ。返り値は新しい行配列と次のキー。
 */
export function pasteIntoStopsRows(
  rows: StopsTableRow[],
  startRowIndex: number,
  startColumnIndex: number,
  matrix: string[][],
  nextKey: () => number,
  targetColumns?: number[],
): { rows: StopsTableRow[]; nextKey: () => number } {
  const current = rows.map((row) => ({ ...row, values: { ...row.values } }));
  const keyFactory = nextKey;
  for (let r = 0; r < matrix.length; r += 1) {
    const targetRow = startRowIndex + r;
    while (current.length <= targetRow) {
      current.push(emptyStopsRow(keyFactory()));
    }
    const row = current[targetRow];
    const line = matrix[r];
    if (!row || !line) continue;
    for (let c = 0; c < line.length; c += 1) {
      const targetColumn = targetColumns?.[c] ?? startColumnIndex + c;
      const column = STOPS_TABLE_COLUMNS[targetColumn];
      if (!column) continue;
      if (row.original && column.name === "stop_id") continue;
      const value = line[c] ?? "";
      row.values = { ...row.values, [column.name]: value };
    }
  }
  return { rows: current, nextKey: keyFactory };
}
