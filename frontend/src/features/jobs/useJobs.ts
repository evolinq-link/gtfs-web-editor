import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { api } from "../../api/client";
import type { Job, Page } from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";

/**
 * Job のサーバ状態（UI 設計 1-8 / 17-3）。
 *
 * ページのコンポーネントと分けているのは、**Job の完了で捨てるキャッシュの
 * 対応表をここ 1 箇所に置く**ためである。画面側に「Job が終わったら再取得」を
 * 書かせると、書き忘れた画面だけ古い表示が残る。
 */

/** 実行中とみなす状態。ポーリングの継続判断に使う。 */
export const RUNNING_STATUSES = new Set(["queued", "running"]);

export function useJobs(params: { datasetId?: number | undefined; status?: string | undefined }) {
  return useQuery({
    queryKey: queryKeys.jobs(params),
    queryFn: () =>
      api.get<Page<Job>>("/api/jobs", {
        query: { dataset_id: params.datasetId, status: params.status, page_size: 50 },
      }),
    // 実行中の Job があるときだけポーリングする（UI 設計 1-8）。
    // 常時ポーリングは無駄なリクエストを生む。
    refetchInterval: (query) =>
      query.state.data?.items.some((job) => RUNNING_STATUSES.has(job.status)) ? 3_000 : false,
  });
}

/**
 * Job の完了を監視して、関係するキャッシュを捨てる（UI 設計 17-3）。
 *
 * Import 完了時は Dataset 配下**全体**を捨てる。行数・Validation・
 * ファイル構成・全テーブルが同時に変わるため、部分的な無効化では
 * 必ず古い表示が残る。
 */
export function useJobCompletionEffect(jobs: Job[] | undefined) {
  const queryClient = useQueryClient();
  const previous = useRef<Map<number, string>>(new Map());

  useEffect(() => {
    if (!jobs) return;

    for (const job of jobs) {
      const before = previous.current.get(job.id);
      const finished = !RUNNING_STATUSES.has(job.status);

      if (before !== undefined && RUNNING_STATUSES.has(before) && finished) {
        if (job.dataset_id !== null) {
          if (job.type.startsWith("IMPORT")) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.dataset(job.dataset_id) });
          } else {
            void queryClient.invalidateQueries({
              queryKey: queryKeys.datasetSummary(job.dataset_id),
            });
            void queryClient.invalidateQueries({
              queryKey: ["dataset", job.dataset_id, "validation"],
            });
          }
        }
        void queryClient.invalidateQueries({ queryKey: queryKeys.datasets() });
      }
      previous.current.set(job.id, job.status);
    }
  }, [jobs, queryClient]);
}
