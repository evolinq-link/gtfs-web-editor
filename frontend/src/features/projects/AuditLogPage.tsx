import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api } from "../../api/client";
import type { ActorRef, Page } from "../../api/types";
import { QueryError } from "../../components/QueryError";
import { TableSkeleton } from "../../components/Skeleton";
import { useDatasets } from "../datasets/useDatasets";
import { useProject } from "./useProjects";

/**
 * 監査ログ（要件26 / 設計書 E-7・E-11）。Project 単位で「誰が・いつ・何を」したか。
 *
 * **見られるのは `view_audit` を持つ Project メンバー**（オーナー、または
 * システム管理者フラグ付きメンバー）。システム管理者でも Project のメンバーで
 * なければ見られない。入口（プロジェクト詳細の「監査ログ」）は権限が無ければ
 * 出さない。URL を直接開いた場合はサーバが 403 を返し、ここでその理由を出す
 * （フロントの分岐だけに頼らない）。
 *
 * ユーザー単位の操作（権限・システム管理者フラグの変更など）は Project に属さない
 * ため、ここには出ない。
 */

interface AuditLogRow {
  id: number;
  user: ActorRef | null;
  dataset_id: number | null;
  dataset_name_snapshot: string | null;
  project_id: number | null;
  action: string;
  entity_type: string | null;
  entity_id: number | null;
  entity_gtfs_id: string | null;
  summary: string | null;
  created_at: string;
}

const PAGE_SIZE = 50;

/** 操作の種類（サーバの `action`）。知らない値はそのまま出す。 */
const ACTION_LABELS: Record<string, string> = {
  CREATE: "作成",
  UPDATE: "変更",
  DELETE: "削除",
  IMPORT: "取り込み",
  EXPORT: "出力",
  COPY_TRIP: "便の複製",
  TIME_SHIFT: "時刻のシフト",
  GENERATE_SHAPE: "形状の生成",
  APPLY_DIFF: "差分の適用",
};

function useAuditLog(projectId: number, datasetId: number | null, page: number) {
  return useQuery({
    queryKey: ["projects", projectId, "audit-log", { datasetId, page }],
    queryFn: () =>
      api.get<Page<AuditLogRow>>(`/api/projects/${projectId}/audit-log`, {
        query: {
          page,
          page_size: PAGE_SIZE,
          ...(datasetId === null ? {} : { dataset_id: datasetId }),
        },
      }),
    enabled: Number.isFinite(projectId),
  });
}

export function AuditLogPage() {
  const params = useParams<{ pid: string }>();
  const projectId = Number(params.pid);
  // **絞り込みとページは URL に持たせる**（戻るで消えない / 表の画面と同じ作法）
  const [searchParams, setSearchParams] = useSearchParams();
  const page = Number(searchParams.get("page") ?? "1");
  const datasetParam = searchParams.get("dataset");
  const datasetId = datasetParam ? Number(datasetParam) : null;

  const project = useProject(projectId);
  const datasets = useDatasets({ projectId, pageSize: 100 });
  const log = useAuditLog(projectId, datasetId, page);

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    // 絞り込み・ページ送りは確定操作なので履歴へ残す
    setSearchParams(next);
  };

  return (
    <div className="space-y-3">
      <nav className="text-xs text-slate-500 dark:text-slate-400">
        <Link to={`/projects/${projectId}`} className="hover:underline">
          {project.data?.name ?? "プロジェクト"}
        </Link>
        <span className="mx-1">/</span>
        <span>監査ログ</span>
      </nav>

      <header>
        <h1 className="text-lg font-semibold">監査ログ</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          このプロジェクトで行われた作成・変更・削除・取り込み・出力などの記録です。新しい順に並びます。
        </p>
      </header>

      <label className="flex items-center gap-2 text-sm">
        <span>Dataset</span>
        <select
          value={datasetId ?? ""}
          onChange={(event) => update({ dataset: event.target.value || null, page: "1" })}
          className="rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
        >
          <option value="">すべて</option>
          {(datasets.data?.items ?? []).map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
      </label>

      {log.isPending ? (
        <TableSkeleton rows={6} columns={6} label="監査ログを読み込み中…" />
      ) : log.isError ? (
        <QueryError
          message="監査ログを取得できませんでした。"
          error={log.error}
          onRetry={() => void log.refetch()}
        />
      ) : log.data.items.length === 0 ? (
        <p className="rounded border border-slate-200 px-4 py-8 text-center text-sm text-slate-500 dark:border-slate-800">
          記録はまだありません。
        </p>
      ) : (
        <>
          <div className="overflow-x-auto rounded border border-slate-200 dark:border-slate-800">
            <table className="w-full text-sm">
              <thead className="border-b border-slate-200 text-left text-xs text-slate-500 dark:border-slate-800">
                <tr>
                  <th className="px-3 py-2 font-medium">日時</th>
                  <th className="px-3 py-2 font-medium">操作した人</th>
                  <th className="px-3 py-2 font-medium">操作</th>
                  <th className="px-3 py-2 font-medium">対象</th>
                  <th className="px-3 py-2 font-medium">Dataset</th>
                  <th className="px-3 py-2 font-medium">内容</th>
                </tr>
              </thead>
              <tbody>
                {log.data.items.map((row) => (
                  <tr key={row.id} className="border-b border-slate-100 last:border-0 dark:border-slate-800">
                    <td className="tabular-nums whitespace-nowrap px-3 py-1.5 text-xs text-slate-500">
                      {new Date(row.created_at).toLocaleString("ja-JP")}
                    </td>
                    <td className="px-3 py-1.5">{row.user?.username ?? "（システム）"}</td>
                    <td className="px-3 py-1.5">{ACTION_LABELS[row.action] ?? row.action}</td>
                    <td className="px-3 py-1.5">
                      {row.entity_type ?? "—"}
                      {row.entity_gtfs_id && (
                        <span className="ml-1 font-mono text-xs text-slate-500">
                          {row.entity_gtfs_id}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-1.5">
                      {row.dataset_id !== null ? (
                        <Link to={`/datasets/${row.dataset_id}`} className="text-sky-700 hover:underline dark:text-sky-400">
                          {row.dataset_name_snapshot ?? `#${row.dataset_id}`}
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="px-3 py-1.5 text-slate-600 dark:text-slate-400">{row.summary ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center gap-2 text-sm">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => update({ page: String(page - 1) })}
              className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40 dark:border-slate-700"
            >
              ‹ 新しい記録
            </button>
            <span className="text-xs text-slate-500">{page} ページ目</span>
            <button
              type="button"
              disabled={!log.data.has_more}
              onClick={() => update({ page: String(page + 1) })}
              className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40 dark:border-slate-700"
            >
              古い記録 ›
            </button>
          </div>
        </>
      )}
    </div>
  );
}
