import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api } from "../../api/client";
import { describeError } from "../../lib/errors";
import type { TableRow } from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";

/**
 * GTFS 行の書き込み（API 設計 6-1）。
 *
 * 無効化ルールは UI 設計 17-3 の表に従う。**行を変えたら一覧と概要
 * （行数・Validation の件数）を捨てる。** 片方だけ捨てると「保存したのに
 * 件数が古い」が起きる。
 *
 * 楽観的更新は使わない（UI 設計 17-4）。GTFS 行の編集は 409 と 422 が
 * 現実的な頻度で起こり、巻き戻しの見え方が混乱を招く。保存中はボタンを
 * 無効化して待つ方が状態が明確になる。
 */

export interface ReferenceCount {
  table: string;
  label: string;
  column: string;
  count: number;
  /** cascade=親に従属 / detach=参照を外す / block=既定では拒否 */
  mode: string;
  cascade_allowed: boolean;
  /** この参照先を消したときに DB の CASCADE で一緒に消える子孫の件数 */
  downstream?: Record<string, number>;
}

export interface ReferencesResponse {
  deletable: boolean;
  total: number;
  references: ReferenceCount[];
}

function invalidate(
  queryClient: ReturnType<typeof useQueryClient>,
  datasetId: number,
  _table: string,
) {
  // 行の変更は他のテーブル（参照先・Trip Editor・地図・Validation 件数）にも
  // 波及するため Dataset 配下をまとめて無効化する。
  // 呼び出し側が完了を待てるよう Promise を返す（作成直後の件数ズレ防止）。
  return queryClient.invalidateQueries({ queryKey: queryKeys.dataset(datasetId) });
}

export function useUpdateRow(datasetId: number, resource: string, table: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { pk: number; values: Record<string, unknown>; version: number }) =>
      api.patch<TableRow>(`/api/datasets/${datasetId}/${resource}/${payload.pk}`, {
        ...payload.values,
        version: payload.version,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["dataset", datasetId, "references"],
      });
      return invalidate(queryClient, datasetId, table);
    },
  });
}

export function useCreateRow(datasetId: number, resource: string, table: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (values: Record<string, unknown>) =>
      api.post<TableRow>(`/api/datasets/${datasetId}/${resource}`, values),
    onSuccess: () => invalidate(queryClient, datasetId, table),
  });
}

export function useRowReferences(datasetId: number, resource: string, pk: number | null) {
  return useQuery({
    queryKey: ["dataset", datasetId, "references", resource, pk],
    queryFn: () =>
      api.get<ReferencesResponse>(`/api/datasets/${datasetId}/${resource}/${pk ?? 0}/references`),
    enabled: pk !== null,
  });
}

export function useDeleteRow(datasetId: number, resource: string, table: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { pk: number; version: number; cascade: string[] }) =>
      api.delete<{
        deleted: TableRow;
        cascaded: Record<string, number>;
        trip_version?: number | null;
      }>(
        `/api/datasets/${datasetId}/${resource}/${payload.pk}`,
        {
          query: {
            version: payload.version,
            // **テーブル名を明示列挙する。** `cascade=true` は API が受け付けない
            // （何が消えるかを名指しした証跡を残すため / API 設計 1-8）
            cascade: payload.cascade.length ? payload.cascade.join(",") : undefined,
          },
        },
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "references"] });
      return invalidate(queryClient, datasetId, table);
    },
  });
}

/** まとめて削除したときの、消せなかった 1 行。 */
export type BulkDeleteFailure = { pk: number; message: string };

/**
 * 選択した行をまとめて消す（UI 設計 6-1）。
 *
 * **1 行ずつ順に送り、失敗しても止めない。** 参照されている行はサーバが 409 で
 * 拒む（要件16）ので、その理由を持ち帰って次へ進む。まとめて消す API を作ると
 * `version` の照合・参照チェック・監査ログを二重に実装することになる。
 *
 * 一覧の再取得は**最後に 1 回だけ**行う（`useDeleteRow` を回すと 1 行ごとに
 * 再取得が走り、50 行選ぶと 50 回問い合わせることになる）。
 */
export function useBulkDeleteRows(datasetId: number, resource: string, table: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async (payload: {
      rows: { pk: number; version: number; parentKey?: string | number | null }[];
      onProgress?: (done: number) => void;
    }) => {
      const failures: BulkDeleteFailure[] = [];
      let done = 0;
      // stop_times / calendar_dates の削除は成功のたびに親 Trip / Service の
      // version が進む。親ごとに最新 version を覚え、同じ親の行にだけ使う。
      const versionsByParent = new Map<string | number, number>();

      for (const row of payload.rows) {
        const parentKey = row.parentKey ?? null;
        const version: number =
          (parentKey !== null ? versionsByParent.get(parentKey) : undefined) ?? row.version;
        try {
          const result: { trip_version?: number | null } = await api.delete<{
            trip_version?: number | null;
          }>(`/api/datasets/${datasetId}/${resource}/${row.pk}`, {
            query: { version },
          });
          if (parentKey !== null && typeof result.trip_version === "number") {
            versionsByParent.set(parentKey, result.trip_version);
          }
        } catch (error) {
          failures.push({
            pk: row.pk,
            message: ApiError.is(error) ? describeError(error).message : "削除できませんでした。",
          });
        }
        payload.onProgress?.((done += 1));
      }

      return {
        deleted: payload.rows.length - failures.length,
        failures,
        tripVersion: null,
      };
    },
    // 途中で失敗しても一覧は必ず合わせ直す
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "references"] });
      return invalidate(queryClient, datasetId, table);
    },
  });
}
