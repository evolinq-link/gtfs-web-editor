/**
 * 表の表示設定の保存（UI 設計 6-1 / 17-1）。
 *
 * 列の表示切替とページサイズを **Dataset × テーブル単位**で localStorage に
 * 保存する。19 テーブルを 1 つのコンポーネントで描くため、テーブルを移動する
 * たびに列選択が消えると実務にならない。
 *
 * サーバへ持たせない理由: 個人の作業環境ごとの好み（画面幅）に依存し、
 * 共有する価値が薄い。設定 API を増やすほどの対価がない。
 */

const PREFIX = "gtfs-server.table";

export interface TableSettings {
  /** 表示する列名。空配列は「spec の既定（先頭 N 列）」を意味する。 */
  columns: string[];
  pageSize: number;
  /**
   * 保存した時点で spec にあった列。
   *
   * **後から増えた列を出すために要る。** 保存された `columns` だけを見ると、
   * 「利用者が外した列」と「保存より後に追加された列」を区別できない。
   * 一度その表を開いた人には新しい列が永久に出ない、という状態になる。
   */
  knownColumns?: string[];
}

export const DEFAULT_PAGE_SIZE = 50;
/** 初期表示の列数。全 170 列を初めから出すと横スクロールで使えない。 */
export const DEFAULT_VISIBLE_COLUMNS = 8;

function keyOf(datasetId: number, table: string): string {
  return `${PREFIX}.${datasetId}.${table}`;
}

export function loadTableSettings(datasetId: number, table: string): TableSettings {
  const fallback: TableSettings = { columns: [], pageSize: DEFAULT_PAGE_SIZE };

  try {
    const raw = window.localStorage.getItem(keyOf(datasetId, table));
    if (!raw) return fallback;

    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return fallback;

    const candidate = parsed as Partial<TableSettings>;
    const strings = (value: unknown): string[] =>
      Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];

    return {
      columns: strings(candidate.columns),
      pageSize:
        typeof candidate.pageSize === "number" && candidate.pageSize > 0
          ? candidate.pageSize
          : DEFAULT_PAGE_SIZE,
      knownColumns: strings(candidate.knownColumns),
    };
  } catch {
    // 壊れた値・localStorage が使えない環境（プライベートモード等）では
    // 既定に落とす。表示設定のために画面を壊さない。
    return fallback;
  }
}

export function saveTableSettings(datasetId: number, table: string, settings: TableSettings): void {
  try {
    window.localStorage.setItem(keyOf(datasetId, table), JSON.stringify(settings));
  } catch {
    // 保存できなくても操作は続行できる（次回開いたときに既定へ戻るだけ）
  }
}

/**
 * 保存済みの選択に、**後から spec に増えた列**を足す。
 *
 * 利用者が明示的に外した列は復活させない（`knownColumns` に入っている列は
 * 「見たうえで外した」と解釈する）。`knownColumns` が無い古い保存値は、
 * 判断材料が無いので**新しい列を足す側に倒す**。列が出ないより出るほうが
 * 気付けるためである。
 *
 * 並びは常に spec の順に揃える（選んだ順に並べると表の列順が安定しない）。
 */
export function mergeNewColumns(
  saved: TableSettings,
  specColumns: string[],
): { columns: string[]; added: string[] } {
  if (saved.columns.length === 0) return { columns: [], added: [] };

  const known = new Set(saved.knownColumns ?? []);
  const selected = new Set(saved.columns);
  const added = specColumns.filter((name) => !known.has(name) && !selected.has(name));

  if (added.length === 0) {
    return { columns: specColumns.filter((name) => selected.has(name)), added: [] };
  }

  const next = new Set([...saved.columns, ...added]);
  return { columns: specColumns.filter((name) => next.has(name)), added };
}
