import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import type {
  Dataset,
  DatasetFile,
  DatasetSummary,
  Page,
  RevisionRole,
  ValidationProfile,
} from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";

/**
 * Dataset のサーバ状態。
 *
 * 無効化ルールは UI 設計 17-3 の表に従う。**Import 完了時は Dataset 配下を
 * すべて捨てる**（行数・Validation・ファイル構成・全テーブルが変わる）。
 */

interface DatasetListParams {
  page?: number | undefined;
  pageSize?: number | undefined;
  q?: string | undefined;
  projectId?: number | undefined;
  status?: string | undefined;
}

export function useDatasets(params: DatasetListParams = {}) {
  return useQuery({
    queryKey: queryKeys.datasets(params as Record<string, unknown>),
    queryFn: () =>
      api.get<Page<Dataset>>("/api/datasets", {
        query: {
          page: params.page,
          page_size: params.pageSize,
          q: params.q,
          project_id: params.projectId,
          status: params.status,
        },
      }),
    staleTime: 10_000,
  });
}

/**
 * Dataset（器）の作成。**取り込みはしない。**
 *
 * 「箱を作る」と「中身を入れる」を分けているのは、取り込みが非同期で
 * 失敗しうるためである。失敗しても箱は残り、やり直せる（API 設計 5-1）。
 */
export function useCreateDataset() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      project_id: number;
      name: string;
      description?: string | null;
      source_type?: string;
    }) => api.post<Dataset>("/api/datasets", payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.datasets() });
      // Project 一覧の Dataset 件数も変わる
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

export function useDatasetSummary(datasetId: number) {
  return useQuery({
    queryKey: queryKeys.datasetSummary(datasetId),
    queryFn: () =>
      api.get<DatasetSummary>(`/api/datasets/${datasetId}/summary`),
    // 取り込み中は進行状況が動くので、この画面を開いている間は短めに追う
    refetchInterval: (query) =>
      query.state.data?.running_jobs.length ? 3_000 : false,
  });
}

export function useDatasetFiles(datasetId: number) {
  return useQuery({
    queryKey: queryKeys.datasetFiles(datasetId),
    queryFn: () => api.get<DatasetFile[]>(`/api/datasets/${datasetId}/files`),
  });
}

/**
 * Dataset の名前・説明・読み取り専用・改正の役割の変更（`PATCH /api/datasets/{id}`）。
 *
 * 版・検証プロファイル・出力対象は別エンドポイント（`useUpdateDatasetSpec`）。
 * こちらは Dataset の名札まわりの設定で、必須区分や検証結果には影響しない。
 */
export function useUpdateDataset() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      datasetId,
      ...body
    }: {
      datasetId: number;
      version: number;
      name?: string;
      description?: string | null;
      is_readonly?: boolean;
      revision_role?: RevisionRole | null;
      clear_revision_role?: boolean;
    }) => api.patch<Dataset>(`/api/datasets/${datasetId}`, body),
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.dataset(variables.datasetId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.datasets() });
      // Project 詳細の Dataset 一覧にも名前が出る
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

/**
 * Dataset の削除（要件16）。
 *
 * **元に戻せない。** 配下の GTFS データ（stop_times 等、数百万行になりうる）
 * もまとめて消える。呼び出し側で確認ダイアログを必ず挟むこと。
 */
export function useDeleteDataset() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      datasetId,
      version,
      deleteOriginal = false,
    }: {
      datasetId: number;
      version: number;
      deleteOriginal?: boolean;
    }) =>
      api.delete<void>(`/api/datasets/${datasetId}`, {
        query: { version, delete_original: deleteOriginal },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.datasets() });
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

/**
 * 仕様の版・検証プロファイル・出力対象の変更（設計書 A-5-6）。
 *
 * **Dataset 単位の設定が主**である。変更すると必須区分が変わるため、
 * 列定義（spec）と Validation の結果の意味が変わる。両方を捨てる。
 */
export function useUpdateDatasetSpec(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      version: number;
      gtfs_jp_version?: string | null;
      validation_profile?: ValidationProfile | null;
      export_target_spec?: string | null;
      fare_attributes_exempt?: boolean | null;
    }) =>
      api.patch<{ dataset: Dataset; revalidation_recommended: boolean }>(
        `/api/datasets/${datasetId}/spec`,
        payload,
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.dataset(datasetId),
      });
      // 必須区分がプロファイル依存なので、表の列定義も取り直す
      void queryClient.invalidateQueries({ queryKey: ["spec"] });
    },
  });
}
