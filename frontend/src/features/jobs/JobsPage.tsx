import { Link } from "react-router-dom";

import type { Job } from "../../api/types";
import { QueryError } from "../../components/QueryError";
import { TableSkeleton } from "../../components/Skeleton";
import { RUNNING_STATUSES, useJobCompletionEffect, useJobs } from "./useJobs";

/**
 * S-16 Jobs（UI 設計 1-8 / 17-3）。
 *
 * **Job の完了時にキャッシュを捨てるのはこの層の責務である。** 各画面に
 * 「Job が終わったら再取得する」コードを書かせない（書かせると取り込み後に
 * 古い一覧が残る画面が必ず出る）。
 */

const STATUS_LABELS: Record<string, string> = {
  queued: "待機中",
  running: "実行中",
  completed: "完了",
  failed: "失敗",
  canceled: "キャンセル",
};

const STATUS_STYLES: Record<string, string> = {
  queued: "bg-[var(--state-neutral-bg)] text-[var(--ui-text)] bg-[var(--ui-surface-subtle)]",
  running: "bg-[var(--ui-accent-soft)] text-[var(--ui-accent)]",
  completed: "bg-[var(--state-success-bg)] text-[var(--state-success-text)]",
  failed: "bg-[var(--state-error-bg)] text-[var(--state-error-text)]",
  canceled: "bg-[var(--state-neutral-bg)] text-[var(--ui-text-muted)] bg-[var(--ui-surface-subtle)] dark:text-[var(--ui-disabled-text)]",
};

function duration(job: Job): string {
  if (!job.started_at) return "—";
  const start = new Date(job.started_at).getTime();
  const end = job.finished_at ? new Date(job.finished_at).getTime() : Date.now();
  const seconds = Math.max(0, Math.round((end - start) / 1000));
  if (seconds < 60) return `${seconds} 秒`;
  return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

export function JobsPage() {
  const jobs = useJobs({});
  useJobCompletionEffect(jobs.data?.items);

  return (
    <div className="space-y-3">
      <h1 className="text-lg font-semibold">処理</h1>
      <p className="text-sm text-[var(--ui-text-muted)]">
        取り込み・検証などの非同期処理の状態。実行中は自動で更新します。
      </p>

      {jobs.isPending && <TableSkeleton rows={5} columns={7} label="処理の一覧を読み込み中…" />}

      {jobs.isError && (
        <QueryError
          message="処理の一覧を取得できませんでした。"
          error={jobs.error}
          onRetry={() => void jobs.refetch()}
        />
      )}

      {jobs.data && (
        <div className="overflow-x-auto rounded border border-[var(--ui-border)]">
          <table className="w-full text-sm">
            <thead className="bg-[var(--ui-surface-subtle)] text-left bg-[var(--ui-surface)]">
              <tr>
                <th className="px-2 py-1.5">#</th>
                <th className="px-2 py-1.5">種別</th>
                <th className="px-2 py-1.5">状態</th>
                <th className="px-2 py-1.5">進行</th>
                <th className="px-2 py-1.5">Dataset</th>
                <th className="px-2 py-1.5">所要</th>
                <th className="px-2 py-1.5">結果</th>
              </tr>
            </thead>
            <tbody>
              {jobs.data.items.length === 0 && (
                <tr>
                  <td colSpan={7} className="px-2 py-6 text-center text-[var(--ui-text-muted)]">
                    処理はありません。
                  </td>
                </tr>
              )}
              {jobs.data.items.map((job) => (
                <tr key={job.id} className="border-t border-[var(--ui-border)]">
                  <td className="px-2 py-1 tabular-nums">{job.id}</td>
                  <td className="px-2 py-1">{job.type}</td>
                  <td className="px-2 py-1">
                    <span
                      className={`rounded px-1.5 py-0.5 text-xs ${STATUS_STYLES[job.status] ?? ""}`}
                    >
                      {job.status === "running" && job.cancel_requested
                        ? "取消要求中"
                        : (STATUS_LABELS[job.status] ?? job.status)}
                    </span>
                  </td>
                  <td className="px-2 py-1">
                    {RUNNING_STATUSES.has(job.status) ? (
                      <span className="inline-flex items-center gap-2">
                        <span className="h-1.5 w-24 overflow-hidden rounded bg-slate-200 bg-[var(--ui-surface-subtle)]">
                          <span
                            className="block h-full bg-[var(--ui-accent)]"
                            style={{ width: `${job.progress}%` }}
                          />
                        </span>
                        <span className="text-xs text-[var(--ui-text-muted)]">{job.step ?? ""}</span>
                      </span>
                    ) : (
                      <span className="text-xs text-[var(--ui-disabled-text)]">—</span>
                    )}
                  </td>
                  <td className="px-2 py-1">
                    {job.dataset_id !== null ? (
                      <Link
                        to={`/datasets/${job.dataset_id}`}
                        className="text-[var(--ui-accent)] hover:underline"
                      >
                        #{job.dataset_id}
                      </Link>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="px-2 py-1 tabular-nums">{duration(job)}</td>
                  <td className="max-w-[24rem] px-2 py-1">
                    {job.error_code ? (
                      <span className="text-[var(--state-error-text)]">
                        {job.error_code}: {job.error_message}
                      </span>
                    ) : job.result ? (
                      <span className="text-xs text-[var(--ui-text-muted)]">
                        {typeof job.result["total_rows"] === "number"
                          ? `${job.result["total_rows"].toLocaleString()} 行`
                          : ""}
                        {typeof job.result["error_count"] === "number"
                          ? ` / ERROR ${job.result["error_count"]}`
                          : ""}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
