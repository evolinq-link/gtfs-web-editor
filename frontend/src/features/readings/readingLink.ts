/**
 * 読み仮名を直す画面への行き先（S-11 / 要件42「問題から入る」導線）。
 *
 * **該当行を指定して開く。** 画面を開いただけでは、どの行を直せばよいかを
 * 利用者が探し直すことになる。テーブル・列・行を渡し、開いた先で
 * 絞り込み・スクロール・フォーカスまで済ませる。
 *
 * 表・Trip Editor・Validation から使うため、コンポーネントの外に置く。
 */

import { READING_LANGUAGE } from "./useReadings";

export function readingFixPath(
  datasetId: number,
  table: string,
  field: string,
  recordPk: number,
): string {
  const query = new URLSearchParams({
    table,
    field,
    record: String(recordPk),
    lang: READING_LANGUAGE,
  });
  return `/datasets/${datasetId}/readings?${query.toString()}`;
}
