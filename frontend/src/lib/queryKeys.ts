/**
 * クエリキー（UI 設計 17-2）。
 *
 * **Dataset を先頭に置く。** Dataset を切り替えたときに配下すべてを
 * 一括で無効化できるようにするためである（`["dataset", ds]` で invalidate）。
 *
 * キーを各コンポーネントで文字列から組み立てると、無効化するときに
 * 綴りが合わず「編集したのに一覧が古いまま」が起きる。ここに集約する。
 */

/**
 * 新規行の初期値のキーに入れる印。
 *
 * 事業者情報（Project 単位）を保存すると**全 Dataset の初期値**が変わるため、
 * Dataset を横断して捨てる必要がある。前方一致では届かないので目印を置く。
 */
export const NEW_ROW_DEFAULTS = "new-row-defaults" as const;

export const queryKeys = {
  datasets: (params?: Record<string, unknown>) =>
    params ? (["datasets", "list", params] as const) : (["datasets"] as const),

  /** Dataset 配下すべて。切替時・Import 完了時にこれで捨てる。 */
  dataset: (ds: number) => ["dataset", ds] as const,

  datasetSummary: (ds: number) => ["dataset", ds, "summary"] as const,
  datasetFiles: (ds: number) => ["dataset", ds, "files"] as const,

  /** テーブル一覧。パラメータまで含めてキャッシュを分ける。 */
  table: (ds: number, table: string, params: Record<string, unknown>) =>
    ["dataset", ds, "table", table, params] as const,
  /** テーブル単位の無効化に使う前方一致キー。 */
  tableAll: (ds: number, table: string) => ["dataset", ds, "table", table] as const,
  /** 単行。参照先の位置を見るなど、表の一覧とは別に 1 行だけ要るとき。 */
  tableRow: (ds: number, table: string, pk: number) =>
    ["dataset", ds, "table", table, "row", pk] as const,
  /**
   * 新規行の初期値（次の ID と事業者情報）。**`tableAll` の下に置く。**
   * 行を作れば次の番号は変わるので、行の書き込みでまとめて捨てられる。
   * 事業者情報を保存したときは `NEW_ROW_DEFAULTS` で横断的に捨てる。
   */
  newRowDefaults: (ds: number, table: string, parentPk: number | null, typedId = "") =>
    ["dataset", ds, "table", table, NEW_ROW_DEFAULTS, parentPk, typedId] as const,

  tripStopTimes: (ds: number, pk: number) => ["dataset", ds, "trip", pk, "stop-times"] as const,
  tripMap: (ds: number, pk: number) => ["dataset", ds, "trip", pk, "map"] as const,
  routeMap: (ds: number, pk: number) => ["dataset", ds, "route", pk, "map"] as const,
  shapePoints: (ds: number, pk: number) => ["dataset", ds, "shape", pk, "points"] as const,

  serviceDetail: (ds: number, pk: number) => ["dataset", ds, "service", pk, "detail"] as const,
  effectiveDates: (ds: number, pk: number, range: { from: string; to: string }) =>
    ["dataset", ds, "service", pk, "effective-dates", range] as const,

  validationLatest: (ds: number) => ["dataset", ds, "validation", "latest"] as const,
  validationRuns: (ds: number) => ["dataset", ds, "validation", "runs"] as const,
  validationIssues: (ds: number, runId: number, params: Record<string, unknown>) =>
    ["dataset", ds, "validation", "runs", runId, "issues", params] as const,
  validationRules: (ds: number) => ["dataset", ds, "validation", "rules"] as const,

  geoStops: (ds: number, params: Record<string, unknown>) =>
    ["dataset", ds, "geo", "stops", params] as const,
  geoBounds: (ds: number) => ["dataset", ds, "geo", "bounds"] as const,

  /** GIS分析レイヤ(Basicプラン向け)の地図配信。 */
  gisLayerFeatures: (ds: number, layerType: string, params: Record<string, unknown>) =>
    ["dataset", ds, "gis-layers", layerType, params] as const,

  /**
   * spec は Dataset に依存しない（プロファイル単位）。
   * **言語もキーに入れる**（表示名はサーバが訳す / UI 設計 1-11）。
   */
  specProfiles: () => ["spec", "profiles"] as const,
  specTables: (profile?: string, lang = "ja") =>
    ["spec", "tables", profile ?? "default", lang] as const,
  specTable: (table: string, profile?: string, lang = "ja") =>
    ["spec", "tables", table, profile ?? "default", lang] as const,

  jobs: (params: Record<string, unknown>) => ["jobs", params] as const,
  job: (id: number) => ["jobs", id] as const,
} as const;
