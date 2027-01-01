import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";

/**
 * 品質チェックの再実行（要件24 / API 設計 5章）。
 *
 * **非同期の Job である。** 数十万行のフィードでは秒で終わらないため、応答は
 * 202 + `job_id` で返る。呼び出し側は Job を追って、終わってから結果を
 * 読み直す（「押したのに件数が変わらない」を作らない）。
 *
 * 読み仮名の画面と品質チェックの画面の両方から押せる。**同じ入口を 2 つ
 * 実装しない**ため、ここに 1 つ置く。
 */
export function useRunValidation(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: () =>
      api.post<{ job_id?: number }>(`/api/datasets/${datasetId}/validation/runs`, {}),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
    },
  });
}
