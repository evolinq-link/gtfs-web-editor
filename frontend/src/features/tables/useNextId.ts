import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { TableSpec } from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";

/**
 * 新規行の初期値（API 設計 6-11）。次の GTFS ID と、事業者情報の 2 種類が入る。
 *
 * **数えるのはサーバである。** 画面は 1 ページ分しか持っていないので、
 * 表示中の行から最大値を求めると飛び番や重複を作る。事業者情報（Project に
 * 1 度入れた会社概要 / 設計書 E-10）も同じ経路で配られる。
 *
 * 何も返らないことがある（`values` が空）。`WEEKDAY` のような意味のある ID や
 * 法人番号を機械が延長しないための仕様で、そのときは欄を空のままにする。
 */

export interface NextIdResponse {
  table: string;
  values: Record<string, string>;
}

export function useNextId(
  datasetId: number,
  table: string,
  parentPk: number | null,
  /**
   * 入力中の ID。**打った ID から決まる値（`stop_code`）を返させるために送る。**
   * 空なら通常の提案（次の ID）を受け取る。
   */
  typedId: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey: queryKeys.newRowDefaults(datasetId, table, parentPk, typedId),
    queryFn: () =>
      api.get<NextIdResponse>(`/api/datasets/${datasetId}/new-row-defaults`, {
        query: {
          table,
          ...(parentPk === null ? {} : { parent_pk: parentPk }),
          ...(typedId === "" ? {} : { stop_id: typedId }),
        },
      }),
    enabled: enabled && Number.isFinite(datasetId) && table !== "",
    // 失敗しても画面は成立する（手で入力できる）。待たせない
    retry: false,
    staleTime: 0,
  });
}

/**
 * 指定した表を参照している列を探す。
 *
 * `parent_pk`（`useNextId` の第 3 引数）に何を渡すかは表ごとに違う
 * （停留所は親の停留所、発着時刻は便）。列名を直に書かず、spec の参照先で
 * 探すことで、列名が変わっても壊れないようにする。
 */
export function referenceColumnTo(spec: TableSpec, table: string): string | null {
  const column = spec.columns.find((item) => item.reference_table === table && item.editable);
  return column?.name ?? null;
}

/**
 * 自分自身を参照する列（`stops.parent_station`）。
 *
 * **停留所の採番は親を選んだかどうかで変わる**（親なら標柱の枝番、
 * 親なしなら新しい停留所の番号）。テーブル名で分岐せず、spec の参照先が
 * 自分自身かどうかで判断する。
 */
export function selfReferenceColumn(spec: TableSpec): string | null {
  return referenceColumnTo(spec, spec.table);
}
