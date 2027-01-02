import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { TableRow } from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";
import { useTableSpecs } from "../tables/useTableData";

/**
 * 読み仮名のサーバ状態（API 設計 6-7）。
 *
 * **保存はセル単位の即時保存**にする（UI 設計 1-4 の例外）。数百件を
 * 「入力してから一括保存」にすると、途中で離脱したときに全部消える。
 *
 * 保存後は読み仮名を含む一覧（GTFS テーブル）と Validation の結果も
 * 古くなるため、UI 設計 17-3 の表どおりに捨てる。
 */

export const READING_LANGUAGE = "ja-Hrkt";

export interface ReadingTarget {
  table: string;
  field: string;
  label: string;
  requirement: string;
  severity_if_missing: "ERROR" | "WARNING";
  /** `useReadingTargets` に language を渡したときだけ入る。 */
  missing_count: number | null;
}

export interface MissingReading {
  table: string;
  field: string;
  label: string;
  record_pk: number;
  record_id: string;
  value: string | null;
  severity: "ERROR" | "WARNING";
}

export interface MissingReadingsResponse {
  items: MissingReading[];
  total: number;
  returned: number;
  truncated: boolean;
  by_severity: Record<string, number>;
  language: string;
}

export interface ReadingValue {
  text: string;
  /** record_id / field_value のどちら由来か（設計書 A-5-4）。 */
  via: string;
  translation_pk: number;
}

export interface ReadingItem {
  table: string;
  record_pk: number;
  record_id: string;
  field: string;
  value: string | null;
  translations: Record<string, ReadingValue>;
}

/**
 * 対象（テーブル×列）の一覧。
 *
 * `language` を渡すと、対象ごとの欠落件数（`missing_count`）も同梱される
 * （「⚪️の翻訳をつくる」入口のパネル用）。件数が要らない呼び出しでは省略して
 * 集計コストを避ける。
 */
export function useReadingTargets(datasetId: number, language?: string) {
  return useQuery({
    queryKey: ["dataset", datasetId, "readings", "targets", language ?? null],
    queryFn: () =>
      api.get<{ targets: ReadingTarget[] }>(`/api/datasets/${datasetId}/readings/targets`, {
        query: { language },
      }),
    staleTime: 5 * 60_000,
  });
}

export function useMissingReadings(
  datasetId: number,
  params: {
    language: string;
    tables?: string | undefined;
    field?: string | undefined;
    enabled?: boolean;
  },
) {
  return useQuery({
    queryKey: ["dataset", datasetId, "readings", "missing", params],
    queryFn: () =>
      api.get<MissingReadingsResponse>(`/api/datasets/${datasetId}/readings/missing`, {
        query: { language: params.language, tables: params.tables, field: params.field },
      }),
    enabled: params.enabled ?? true,
  });
}

/** 設定済みも含めた一覧（「未設定のみ」を外したとき）。 */
export function useReadings(
  datasetId: number,
  params: { table: string; field: string; languages: string[]; enabled: boolean },
) {
  return useQuery({
    queryKey: ["dataset", datasetId, "readings", "list", params],
    queryFn: () =>
      api.get<{ items: ReadingItem[] }>(`/api/datasets/${datasetId}/readings`, {
        query: {
          table: params.table,
          field: params.field,
          languages: params.languages.join(","),
          limit: 200,
        },
      }),
    enabled: params.enabled,
  });
}

export interface UpsertPayload {
  table: string;
  field: string;
  record_pk: number;
  language: string;
  text: string;
  method?: "record_id" | "field_value";
}

export function useUpsertReading(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: UpsertPayload) =>
      api.put<ReadingValue & { language: string }>(`/api/datasets/${datasetId}/readings`, payload),
    onSuccess: () => {
      // 読み仮名は一覧（readings を同梱する）と Validation の両方に影響する
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "readings"] });
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "table"] });
      void queryClient.invalidateQueries({ queryKey: queryKeys.datasetSummary(datasetId) });
    },
  });
}

export function useDeleteReading(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (params: { table: string; field: string; record_pk: number; language: string }) =>
      api.delete<{ deleted: number }>(`/api/datasets/${datasetId}/readings`, {
        query: params,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "readings"] });
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "table"] });
    },
  });
}

export interface SameValueResponse {
  value: string | null;
  count: number;
  records: { record_pk: number; record_id: string }[];
  record_reading_count: number;
}

/**
 * 同じ表記の行を数える（一括設定を持ちかけるため）。
 *
 * **確定した瞬間に 1 回だけ引く。** 一覧に件数を混ぜると、画面を開くだけで
 * 全行ぶんの集計を走らせることになる（読み仮名の一覧は数千行になる）。
 */
export function useSameValue(datasetId: number) {
  return useMutation({
    mutationFn: (params: { table: string; field: string; recordPk: number; language: string }) =>
      api.get<SameValueResponse>(`/api/datasets/${datasetId}/readings/same-value`, {
        query: {
          table: params.table,
          field: params.field,
          record_pk: params.recordPk,
          language: params.language,
        },
      }),
  });
}

export interface FocusRow {
  table: string;
  field: string;
  recordPk: number;
  recordId: string;
  value: string;
  /** 現在の読み仮名（未設定なら空文字）。 */
  current: string;
}

/**
 * 表から指定された 1 行を直接引く（要件42 の「問題から入る」導線）。
 *
 * **未設定の一覧に頼らない。** 一覧には上限（500 件）があり、数千件あるフィード
 * では指定された行が載らない。単行取得（`GET /{resource}/{pk}`）は読み仮名を
 * 同梱しているので、これで値と現在の読みが両方そろう。
 */
export function useFocusRow(
  datasetId: number,
  table: string,
  field: string,
  recordPk: string | null,
  language: string,
): { row: FocusRow | null } {
  const specs = useTableSpecs();
  const resource = specs.data?.tables.find((item) => item.table === table)?.resource ?? table;
  const enabled = Boolean(table && field && recordPk) && specs.data !== undefined;

  const query = useQuery({
    queryKey: ["dataset", datasetId, "readings", "focus", table, field, recordPk],
    queryFn: () => api.get<TableRow>(`/api/datasets/${datasetId}/${resource}/${recordPk ?? ""}`),
    enabled,
  });

  if (!query.data || !recordPk) return { row: null };

  const value = query.data[field];
  const reading = query.data.readings?.[field]?.[language];
  const idColumn = specs.data?.tables.find((item) => item.table === table)?.primary_gtfs_id;
  const recordId = idColumn && typeof query.data[idColumn] === "string" ? query.data[idColumn] : "";

  return {
    row: {
      table,
      field,
      recordPk: Number(recordPk),
      recordId,
      value: typeof value === "string" ? value : "",
      current: reading ?? "",
    },
  };
}
