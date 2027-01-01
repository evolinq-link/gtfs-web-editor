import type { TableSpec, ValidationIssue } from "../../api/types";
import { readingFixPath } from "../readings/readingLink";

/**
 * 指摘から「直す画面」への行き先（要件42 / UI 設計 11-1）。
 *
 * **指摘を見せるだけでは作業にならない。** 「stops の 3 行目に緯度が無い」と
 * 言われた人は、次にその行を探すことになる。ここでその手間を無くす。
 *
 * 行き先の決め方には順序がある。
 *
 *   1. 読み仮名の欠落は**専用画面**へ。表を開いても読み仮名は直せない
 *      （値は translations にあり、表の列ではない）
 *   2. `feed_info` は設定画面へ。1 行しか持てない表なので pk を使わない
 *   3. 専用の編集画面を持つ表（trips / services / shapes）はそこへ。
 *      **ただし指摘の表とその画面の表が一致するときだけ。** `calendar_dates`
 *      の pk を services の画面に渡すと、別の運行日を開いてしまう
 *   4. それ以外は一覧を `pk` で 1 行に絞って開く。**内部 pk で絞る**のは、
 *      ID が重複した壊れたフィード（まさに指摘が出る状況）でも行が定まるため
 *
 * 重複の指摘だけは例外で、GTFS ID で絞る。**重複は 2 行を並べて見ないと
 * 直せない**（どちらを残すのかを決める作業である）。
 */
const READING_CODES = new Set(["JP_MISSING_STOP_NAME_READING", "JP_MISSING_RECOMMENDED_READING"]);

/** 専用の編集画面を持つ表。ルートは `/datasets/{ds}/{表}/{pk}`。 */
const OWN_EDITOR_TABLES = new Set(["trips", "services", "shapes"]);

export interface IssueLink {
  path: string;
  label: string;
}

/**
 * @param specs テーブル定義。**まだ読み込めていないときは `null`** を渡す。
 *   `null` と「その表が無い」を区別する — 読み込み中に「リンクが無い」と
 *   描いてしまうと、直せるはずの指摘が直せないものに見える。
 */
/**
 * ファイル名から表を引く（`feed_info.txt` → `feed_info`）。
 *
 * **ファイル単位の指摘にも行き先を作る。** 「列がありません」「データ行が
 * ありません」は行を指せないが、直す場所は決まっている（その表の画面）。
 * 行き先が無いと、指摘を読んでからどこへ行くかを利用者が探すことになる。
 */
function specForFile(
  filename: string | null,
  specs: Map<string, TableSpec> | null,
): TableSpec | undefined {
  if (!filename || specs === null) return undefined;
  for (const spec of specs.values()) {
    if (spec.gtfs_file === filename) return spec;
  }
  return undefined;
}

export function issueFixLink(
  datasetId: number,
  issue: ValidationIssue,
  specs: Map<string, TableSpec> | null,
): IssueLink | null {
  // 行が分かる指摘は `entity_table`、ファイル単位の指摘は `filename` から引く
  const fileSpec = specForFile(issue.filename, specs);
  const table = issue.entity_table ?? fileSpec?.table ?? null;
  if (!table) return null;

  const spec = specs?.get(table) ?? fileSpec;
  const name = spec?.label ?? table;

  if (READING_CODES.has(issue.code) && issue.column_name && issue.entity_pk !== null) {
    return {
      path: readingFixPath(datasetId, table, issue.column_name, issue.entity_pk),
      label: "読み仮名を設定する",
    };
  }

  // **知らない表へは送らない。** 画面が無い先へのリンクは、押して初めて
  // 「テーブルが見つかりません」になる（読み仮名だけは表を経由しないので上で処理済み）
  if (specs !== null && spec === undefined) return null;

  // **1 行しか持てない表は設定画面へ。** 表で見せない画面なので `resource` を使う
  if (spec?.single_row) {
    return { path: `/datasets/${datasetId}/${spec.resource}`, label: `${name}の設定を開く` };
  }

  // 行が特定できない指摘（ファイルが空・列が無い・ファイルが無い）は表そのものへ
  if (issue.entity_pk === null) {
    const needsRows = issue.code === "EMPTY_FILE" || issue.code === "MISSING_REQUIRED_FILE";
    // **列の指摘は、その列を出した状態で開く。** 既定の列表示は 8 列までで、
    // 「route_color がありません」を読んで開いてもその列が無いことがある
    const column = !needsRows && issue.column_name ? `?col=${issue.column_name}` : "";
    return {
      path: `/datasets/${datasetId}/tables/${table}${column}`,
      // **次にすることを書く。** 空の表は「開く」より「行を追加する」が作業である
      label: needsRows ? `${name}に行を追加` : `${name}を開く`,
    };
  }

  if (OWN_EDITOR_TABLES.has(table)) {
    return { path: `/datasets/${datasetId}/${table}/${issue.entity_pk}`, label: `${name}を開く` };
  }

  const duplicate = issue.code.includes("DUPLICATE");
  const idColumn = spec?.primary_gtfs_id ?? null;
  if (duplicate && idColumn && issue.entity_gtfs_id) {
    return {
      path:
        `/datasets/${datasetId}/tables/${table}` +
        `?f=${idColumn}:eq:${encodeURIComponent(issue.entity_gtfs_id)}`,
      label: "重複している行を並べる",
    };
  }

  return {
    path: `/datasets/${datasetId}/tables/${table}?f=pk:eq:${issue.entity_pk}`,
    label: `${name}の該当行を開く`,
  };
}
