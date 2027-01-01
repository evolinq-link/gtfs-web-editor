import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { api } from "../../api/client";
import type { Job, RevisionRole } from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";
import { RUNNING_STATUSES } from "../jobs/useJobs";

/**
 * 取り込みの API 呼び出し（API 設計 5-2 / UI 設計 13-1）。
 *
 * **取り込みは非同期である。** POST は 202 で `job_id` を返すだけで、
 * 本体は Worker が実行する。画面は Job を追いかけて進行と結果を出す。
 */

export interface ImportLimits {
  max_upload_size: number;
  max_extracted_size: number;
  max_entries: number;
  max_compression_ratio: number;
  download_timeout: number;
}

/** 上限は環境変数で決まる。**フロントに定数を置かない。** */
export function useImportLimits() {
  return useQuery({
    queryKey: ["import", "limits"],
    queryFn: () => api.get<ImportLimits>("/api/import/limits"),
    staleTime: 5 * 60_000,
  });
}

export interface JobAccepted {
  job_id: number;
  type: string;
  status: string;
}

export function useUploadImport(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { file: File; replace: boolean }) => {
      const form = new FormData();
      form.append("file", payload.file);
      form.append("replace", String(payload.replace));
      return api.post<JobAccepted>(
        `/api/datasets/${datasetId}/import/upload`,
        form,
      );
    },
    onSuccess: () => {
      // Job 一覧と Dataset の状態（importing になる）を取り直す
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.datasetSummary(datasetId),
      });
    },
  });
}

export function useUrlImport(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { url: string; replace: boolean }) =>
      api.post<JobAccepted>(`/api/datasets/${datasetId}/import/url`, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.datasetSummary(datasetId),
      });
    },
  });
}

/**
 * 1 つの Job を追う。
 *
 * 実行中だけポーリングする。終わったら止める（UI 設計 1-8）。
 */
export function useJob(jobId: number | null) {
  return useQuery({
    queryKey: queryKeys.job(jobId ?? 0),
    queryFn: () => api.get<Job>(`/api/jobs/${jobId ?? 0}`),
    enabled: jobId !== null,
    refetchInterval: (query) =>
      query.state.data && RUNNING_STATUSES.has(query.state.data.status)
        ? 1_500
        : false,
  });
}

export function useCancelJob() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (jobId: number) => api.post<Job>(`/api/jobs/${jobId}/cancel`),
    onSuccess: (job) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.job(job.id) });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

/**
 * 取り込み結果（Job の `result`）。
 *
 * **版の判定を必ず画面に出す。** 判定は推定なので、利用者に確認して
 * もらう必要がある（UI 設計 13-1 / 設計書 G-1）。
 */
export interface ImportResult {
  validation_run_id: number | null;
  error_count: number;
  warning_count: number;
  info_count: number;
  gtfs_jp_version: string | null;
  version_reason: string | null;
  version_confident: boolean;
  row_counts: Record<string, number>;
  total_rows: number;
  unknown_files: string[];
  file_count: number;
  duration_s: number;
}

export function importResultOf(job: Job | undefined): ImportResult | null {
  if (!job || job.status !== "completed" || job.result === null) return null;
  const result = job.result as Partial<ImportResult>;
  if (typeof result.total_rows !== "number") return null;
  return result as ImportResult;
}

/** バイト数を読める単位にする。上限表示と選択したファイルのサイズに使う。 */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  return `${value.toFixed(value >= 10 || unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
}

// -----------------------------------------------------------------------------
// GTFS データリポジトリ（API 設計 5-2）
// -----------------------------------------------------------------------------
export interface Repository {
  name: string;
  label: string;
  /** false なら検索 UI を無効表示する。**アップロードは無効化しない。** */
  available: boolean;
  supports_search: boolean;
  supports_prefecture_filter: boolean;
  feed_count: number | null;
  reason: string | null;
  catalog_url: string | null;
  terms_url: string | null;
}

export interface RegistryFeed {
  organization_id: string;
  organization_name: string;
  organization_web_url: string | null;
  feed_id: string;
  feed_name: string;
  key: string;
  prefecture_id: number | null;
  prefecture: string | null;
  valid_from: string | null;
  valid_to: string | null;
  /** 有効期間が過ぎた版。**取り込めるが警告する。** */
  expired: boolean;
  license_id: string | null;
  license_url: string | null;
  page_url: string | null;
  last_updated_at: string | null;
  published_at: string | null;
}

export interface RegistrySearchResult {
  registry: string;
  items: RegistryFeed[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  /** 都道府県の対応表。**API はコードしか返さないためサーバが添える。** */
  prefectures: { id: number; name: string }[];
}

/**
 * gtfs-data.jp の版指定。current 以外は過去・予告の版を選ぶ。
 *
 * **current 以外は有効期間などのメタデータを伴わない。** カタログ検索が
 * 「現在」の版しか返さないため、選んだ版そのものの情報ではなく誤解を招く
 * （バックエンド `feed_registry/base.py` と同じ理由）。
 */
export type FeedRid =
  | "prev_3"
  | "prev_2"
  | "prev_1"
  | "current"
  | "next_1"
  | "next_2"
  | "next_3"
  | "next";

export const FEED_RID_ORDER: FeedRid[] = [
  "prev_3",
  "prev_2",
  "prev_1",
  "current",
  "next_1",
  "next_2",
  "next_3",
  "next",
];

export const FEED_RID_LABELS: Record<FeedRid, string> = {
  prev_3: "3つ前の版",
  prev_2: "2つ前の版",
  prev_1: "1つ前の版",
  current: "現在の版",
  next_1: "次の版（予告）",
  next_2: "次の次の版（予告）",
  next_3: "3つ先の版（予告）",
  next: "次の版（無ければ現在）",
};

export function useRepositories() {
  return useQuery({
    queryKey: ["import", "repositories"],
    queryFn: () => api.get<{ items: Repository[] }>("/api/import/repositories"),
    staleTime: 5 * 60_000,
    // **アプリ既定の再試行に任せる。** ここだけ `retry: false` にしていたため、
    // バックエンドが外部カタログの取得に一時的に失敗しただけでも「リポジトリ」
    // がウィザードを開き直すまでずっと選べないままになっていた。
  });
}

export function useRegistryFeeds(
  registry: string,
  params: {
    keyword: string;
    prefectureId: number | null;
    includeExpired: boolean;
  },
  enabled: boolean,
) {
  return useQuery({
    queryKey: ["import", "repositories", registry, "feeds", params],
    queryFn: () =>
      api.get<RegistrySearchResult>(
        `/api/import/repositories/${registry}/feeds`,
        {
          query: {
            q: params.keyword || undefined,
            pref_id: params.prefectureId ?? undefined,
            include_expired: params.includeExpired,
            limit: 50,
          },
        },
      ),
    enabled,
    retry: false,
    placeholderData: keepPreviousData,
  });
}

/**
 * リポジトリからの取り込み。
 *
 * **URL を送らない。** サーバが `organization_id` / `feed_id` から解決する
 * （署名付き URL の期限があり、任意の URL を取り込み経路へ入れないため）。
 */
export function useRepositoryImport(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      repository: string;
      organization_id: string;
      feed_id: string;
      replace: boolean;
      revision_role?: RevisionRole | null;
      rid?: FeedRid;
    }) =>
      api.post<JobAccepted>(
        `/api/datasets/${datasetId}/import/repository`,
        payload,
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.datasetSummary(datasetId),
      });
    },
  });
}
