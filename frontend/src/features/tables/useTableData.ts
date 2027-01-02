import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { TableListResponse, TableRow, TableSpec, TableSpecList } from "../../api/types";
import { useI18n } from "../../i18n/context";
import { queryKeys } from "../../lib/queryKeys";

/**
 * GTFS テーブルの列定義と行の取得。
 *
 * **列定義はサーバから取る**（API 設計 6-10）。19 テーブル × 170 列の型・
 * ラベル・必須区分・許可演算子をフロントに書き写すと、`app/gtfs/spec` と
 * 必ず乖離する。表・フィルタ UI・（M6 の）編集フォームはこの定義から作る。
 */

export interface FilterEntry {
  /** 列名。参照列の内部 pk 指定は `route_id_pk` のように `_pk` を付ける。 */
  column: string;
  op: string;
  value: string;
}

export interface TableQueryParams {
  page?: number | undefined;
  pageSize?: number | undefined;
  sort?: string | undefined;
  q?: string | undefined;
  fields?: string[] | undefined;
  after?: number | undefined;
  filters?: FilterEntry[] | undefined;
}

/**
 * 仕様メタデータの取得（API 設計 6-10）。
 *
 * **表示名は画面で訳さない。** テーブル名・列名・列挙値は spec が持つので、
 * 言語を `?lang=` で渡してサーバに選ばせる。画面に訳を写すと spec と乖離し、
 * 列が増えたときに日本語だけ出る／英語だけ出るという状態になる。
 */
export function useTableSpecs(profile?: string) {
  const { lang } = useI18n();
  return useQuery({
    queryKey: queryKeys.specTables(profile, lang),
    queryFn: () =>
      api.get<TableSpecList>("/api/spec/tables", {
        query: { profile: profile ?? undefined, lang },
      }),
    // 仕様は動かない。画面遷移のたびに取り直す必要がない
    staleTime: 5 * 60_000,
  });
}

export function useTableSpec(table: string | undefined, profile?: string) {
  const { lang } = useI18n();
  return useQuery({
    queryKey: queryKeys.specTable(table ?? "", profile, lang),
    queryFn: () =>
      api.get<TableSpec>(`/api/spec/tables/${table ?? ""}`, {
        query: { profile: profile ?? undefined, lang },
      }),
    enabled: Boolean(table),
    staleTime: 5 * 60_000,
  });
}

/** フィルタを `?<column>=<op>:<value>` のクエリへ変換する（API 設計 1-6）。 */
export function filtersToQuery(filters: FilterEntry[] | undefined): Record<string, string> {
  const query: Record<string, string> = {};
  for (const filter of filters ?? []) {
    if (!filter.column) continue;
    // isnull は値を持たない
    if (filter.op === "isnull") {
      query[filter.column] = `isnull:${filter.value || "true"}`;
      continue;
    }
    if (filter.value === "") continue;
    query[filter.column] = `${filter.op}:${filter.value}`;
  }
  return query;
}

function toQuery(params: TableQueryParams): Record<string, string | number | undefined> {
  return {
    page: params.page,
    page_size: params.pageSize,
    sort: params.sort,
    q: params.q,
    fields: params.fields?.length ? params.fields.join(",") : undefined,
    after: params.after,
    ...filtersToQuery(params.filters),
  };
}

export function useTableRows(
  datasetId: number,
  resource: string | undefined,
  table: string | undefined,
  params: TableQueryParams,
  enabled = true,
) {
  return useQuery({
    queryKey: queryKeys.table(datasetId, table ?? "", params as Record<string, unknown>),
    queryFn: () =>
      api.get<TableListResponse>(`/api/datasets/${datasetId}/${resource ?? ""}`, {
        query: toQuery(params),
      }),
    enabled: Boolean(resource) && enabled,
  });
}

/** サーバの 1 ページの上限（`app/repositories/pagination.py::MAX_PAGE_SIZE`）。 */
const SERVER_MAX_PAGE_SIZE = 200;

/**
 * 表の全行を取る（路線・停留所などの選択肢を作るためのドロップダウン用）。
 *
 * **`stop_times`/`shape_points` のような巨大表では使えない。** それらは
 * `keyset_only` でサーバが `page` 自体を拒否するため（要件36 の「全件取得の
 * 禁止」）、このフックを向けると 1 ページ目の取得で 422 になる。**規模が
 * 小さいと分かっている参照表（`routes` 等）専用。** 1 ページ 200 件ずつ
 * `has_more` が false になるまで順に取り、結合した配列を返す。
 *
 * ドロップダウンで「200件を超えると選べない」という事故を防ぐ目的なので、
 * 検索して絞り込む使い方（`ReferencePicker`）が要る画面ではこちらではなく
 * そちらを使う。
 */
export function useAllTableRows(
  datasetId: number,
  resource: string | undefined,
  table: string | undefined,
  params: Omit<TableQueryParams, "page" | "pageSize"> = {},
  enabled = true,
) {
  return useQuery({
    queryKey: queryKeys.table(datasetId, table ?? "", { ...params, all: true }),
    queryFn: async () => {
      const items: TableRow[] = [];
      let page = 1;
      for (;;) {
        const response = await api.get<TableListResponse>(`/api/datasets/${datasetId}/${resource ?? ""}`, {
          query: toQuery({ ...params, page, pageSize: SERVER_MAX_PAGE_SIZE }),
        });
        items.push(...response.items);
        if (!response.has_more) break;
        page += 1;
      }
      return items;
    },
    enabled: Boolean(resource) && enabled,
  });
}

/**
 * 単行の取得。
 *
 * 一覧に出ていない行を 1 件だけ見たいときに使う（参照先の座標を知って地図の
 * 初期表示を決めるなど）。**一覧のページに載っているかどうかに頼らない。**
 */
export function useTableRow(
  datasetId: number,
  resource: string | undefined,
  table: string | undefined,
  pk: number | null,
) {
  return useQuery({
    queryKey: queryKeys.tableRow(datasetId, table ?? "", pk ?? 0),
    queryFn: () => api.get<TableRow>(`/api/datasets/${datasetId}/${resource ?? ""}/${pk ?? 0}`),
    enabled: Boolean(resource) && pk !== null,
    staleTime: 30_000,
  });
}

/** Trip 配下の停車時刻。1 Trip 分をまとめて取る（API 設計 6-3）。 */
export function useTripStopTimes(datasetId: number, tripPk: number | undefined) {
  return useQuery({
    queryKey: queryKeys.tripStopTimes(datasetId, tripPk ?? 0),
    queryFn: () =>
      api.get<TableListResponse>(`/api/datasets/${datasetId}/trips/${tripPk ?? 0}/stop-times`),
    enabled: Boolean(tripPk),
  });
}
