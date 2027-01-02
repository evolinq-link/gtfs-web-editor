import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api } from "../../api/client";
import type { ActorRef, Page } from "../../api/types";
import { Breadcrumbs } from "../../components/Breadcrumbs";
import { Icon } from "../../components/Icon";
import { QueryError } from "../../components/QueryError";
import { TableSkeleton } from "../../components/Skeleton";
import { DatasetLayout } from "../datasets/DatasetLayout";
import { useDatasets } from "../datasets/useDatasets";
import { useProject } from "./useProjects";
import { useProjectMembers } from "./useProjectMembers";

/**
 * 監査ログ（要件26 / 設計書 E-7・E-11）。Project 単位で「誰が・いつ・何を」したか。
 *
 * **見られるのは `view_audit` を持つ Project メンバー**（オーナー、または
 * システム管理者フラグ付きメンバー）。システム管理者でも Project のメンバーで
 * なければ見られない。入口（プロジェクト詳細の「変更履歴（監査ログ）」）は
 * 権限が無ければ出さない。URL を直接開いた場合はサーバが 403 を返し、ここで
 * その理由を出す（フロントの分岐だけに頼らない）。
 *
 * `?dataset=` が付いているときは Dataset のサイドバー・パンくずを維持する。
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
  diff: string | null;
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

const ACTION_DOT: Record<string, string> = {
  CREATE: "var(--state-success-text)",
  COPY_TRIP: "var(--state-success-text)",
  GENERATE_SHAPE: "var(--state-success-text)",
  UPDATE: "var(--state-info-text)",
  TIME_SHIFT: "var(--state-info-text)",
  APPLY_DIFF: "var(--state-info-text)",
  IMPORT: "var(--ui-accent)",
  EXPORT: "var(--ui-text-muted)",
  DELETE: "var(--state-error-text)",
};

interface AuditLogFilters {
  datasetId: number | null;
  action: string | null;
  userId: number | null;
  dateFrom: string | null;
  dateTo: string | null;
  page: number;
}

function useAuditLog(projectId: number, filters: AuditLogFilters) {
  return useQuery({
    queryKey: ["projects", projectId, "audit-log", filters],
    queryFn: () =>
      api.get<Page<AuditLogRow>>(`/api/projects/${projectId}/audit-log`, {
        query: {
          page: filters.page,
          page_size: PAGE_SIZE,
          ...(filters.datasetId === null ? {} : { dataset_id: filters.datasetId }),
          ...(filters.action === null ? {} : { action: filters.action }),
          ...(filters.userId === null ? {} : { user_id: filters.userId }),
          ...(filters.dateFrom === null ? {} : { date_from: filters.dateFrom }),
          ...(filters.dateTo === null ? {} : { date_to: filters.dateTo }),
        },
      }),
    enabled: Number.isFinite(projectId),
  });
}

export function AuditLogPage() {
  const params = useParams<{ pid: string }>();
  const projectId = Number(params.pid);
  const [searchParams] = useSearchParams();
  const datasetParam = searchParams.get("dataset");
  const datasetId = datasetParam ? Number(datasetParam) : null;

  if (datasetId !== null && Number.isFinite(datasetId)) {
    return (
      <DatasetLayout datasetIdOverride={datasetId}>
        <AuditLogContent projectId={projectId} inDataset />
      </DatasetLayout>
    );
  }
  return <AuditLogContent projectId={projectId} inDataset={false} />;
}

function AuditLogContent({
  projectId,
  inDataset,
}: {
  projectId: number;
  inDataset: boolean;
}) {
  // **絞り込みとページは URL に持たせる**（戻るで消えない / 表の画面と同じ作法）
  const [searchParams, setSearchParams] = useSearchParams();
  const numberParam = (key: string): number | null => {
    const raw = searchParams.get(key);
    if (raw === null || raw === "") return null;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? parsed : null;
  };
  const filters: AuditLogFilters = {
    datasetId: numberParam("dataset"),
    action: searchParams.get("action") || null,
    userId: numberParam("user_id"),
    dateFrom: searchParams.get("date_from") || null,
    dateTo: searchParams.get("date_to") || null,
    page: Number(searchParams.get("page") ?? "1"),
  };

  const project = useProject(projectId);
  const datasets = useDatasets({ projectId, pageSize: 100 });
  const members = useProjectMembers(projectId);
  const log = useAuditLog(projectId, filters);

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    // 絞り込み・ページ送りは確定操作なので履歴へ残す
    setSearchParams(next);
  };

  const hasFilter =
    filters.datasetId !== null ||
    filters.action !== null ||
    filters.userId !== null ||
    filters.dateFrom !== null ||
    filters.dateTo !== null;

  // 削除済みの利用者など、メンバー一覧に無い操作者も現在のページから拾う。
  const actors = new Map<number, string>();
  for (const member of members.data ?? []) {
    actors.set(member.user.id, member.user.username);
  }
  for (const row of log.data?.items ?? []) {
    if (row.user) actors.set(row.user.id, row.user.username);
  }

  return (
    <div className="space-y-4">
      {!inDataset && (
        <Breadcrumbs
          items={[
            { label: "プロジェクト", to: "/dashboard" },
            { label: project.data?.name ?? "プロジェクト", to: `/projects/${projectId}` },
            { label: "変更履歴（監査ログ）" },
          ]}
        />
      )}

      <header>
        <h1 className="text-xl font-bold">変更履歴（監査ログ）</h1>
        <p className="mt-0.5 text-sm text-[var(--ui-text-muted)]">
          このプロジェクトで行われた作成・変更・削除・取り込み・出力などの記録です。新しい順に並びます。
        </p>
      </header>

      <div className="sticky top-16 z-10 flex flex-wrap items-end gap-3 rounded-[var(--radius-card)] border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2.5 text-sm shadow-[var(--ui-shadow)]">
        <label className="flex flex-col gap-1">
          <span className="text-xs font-semibold text-[var(--ui-text-muted)]">Dataset</span>
          <select
            value={filters.datasetId ?? ""}
            onChange={(event) =>
              update({ dataset: event.target.value || null, page: "1" })
            }
            className="h-8 rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-sm"
          >
            <option value="">すべて</option>
            {(datasets.data?.items ?? []).map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-xs font-semibold text-[var(--ui-text-muted)]">操作者</span>
          <select
            value={filters.userId ?? ""}
            onChange={(event) =>
              update({ user_id: event.target.value || null, page: "1" })
            }
            className="h-8 rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-sm"
          >
            <option value="">すべて</option>
            {[...actors.entries()]
              .sort((a, b) => a[1].localeCompare(b[1]))
              .map(([id, username]) => (
                <option key={id} value={id}>
                  {username}
                </option>
              ))}
          </select>
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-xs font-semibold text-[var(--ui-text-muted)]">種別</span>
          <select
            value={filters.action ?? ""}
            onChange={(event) =>
              update({ action: event.target.value || null, page: "1" })
            }
            className="h-8 rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-sm"
          >
            <option value="">すべて</option>
            {Object.entries(ACTION_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-xs font-semibold text-[var(--ui-text-muted)]">開始日</span>
          <input
            type="date"
            value={filters.dateFrom ?? ""}
            onChange={(event) =>
              update({ date_from: event.target.value || null, page: "1" })
            }
            className="h-8 rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-xs font-semibold text-[var(--ui-text-muted)]">終了日</span>
          <input
            type="date"
            value={filters.dateTo ?? ""}
            onChange={(event) =>
              update({ date_to: event.target.value || null, page: "1" })
            }
            className="h-8 rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-sm"
          />
        </label>

        {hasFilter && (
          <button
            type="button"
            onClick={() =>
              update({
                action: null,
                user_id: null,
                date_from: null,
                date_to: null,
                page: "1",
              })
            }
            className="ml-auto inline-flex h-8 items-center gap-1 rounded border border-[var(--ui-border)] px-2.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
          >
            <Icon name="close" size={12} />
            絞り込みを解除
          </button>
        )}
      </div>

      {log.isPending ? (
        <TableSkeleton rows={6} columns={6} label="変更履歴を読み込み中…" />
      ) : log.isError ? (
        <QueryError
          message="監査ログを取得できませんでした。"
          error={log.error}
          onRetry={() => void log.refetch()}
        />
      ) : log.data.items.length === 0 ? (
        <div className="app-card px-4 py-10 text-center text-sm text-[var(--ui-text-muted)]">
          <p>{hasFilter ? "条件に一致する記録はありません。" : "記録はまだありません。"}</p>
          {hasFilter && (
            <button
              type="button"
              onClick={() =>
                update({
                  action: null,
                  user_id: null,
                  date_from: null,
                  date_to: null,
                  page: "1",
                })
              }
              className="mt-2 rounded border border-[var(--ui-border)] px-2.5 py-1 text-xs text-[var(--ui-text)] hover:bg-[var(--ui-surface-subtle)]"
            >
              絞り込みを解除
            </button>
          )}
        </div>
      ) : (
        <>
          <div className="app-card overflow-x-auto">
            <table className="data-table w-full text-sm">
              <thead className="sticky top-0 z-[5] text-left">
                <tr>
                  <th>日時</th>
                  <th>操作した人</th>
                  <th>操作</th>
                  <th>対象</th>
                  <th>Dataset</th>
                  <th>内容</th>
                </tr>
              </thead>
              <tbody>
                {log.data.items.map((row) => (
                  <tr key={row.id}>
                    <td className="num whitespace-nowrap text-xs text-[var(--ui-text-muted)]">
                      <time dateTime={row.created_at}>
                        {new Date(row.created_at).toLocaleString("ja-JP")}
                      </time>
                    </td>
                    <td className="whitespace-nowrap">{row.user?.username ?? "（システム）"}</td>
                    <td className="whitespace-nowrap">
                      <span className="inline-flex items-center gap-1.5">
                        <span
                          aria-hidden
                          className="inline-block h-2 w-2 rounded-full"
                          style={{
                            backgroundColor:
                              ACTION_DOT[row.action] ?? "var(--ui-disabled-text)",
                          }}
                        />
                        {ACTION_LABELS[row.action] ?? row.action}
                      </span>
                    </td>
                    <td className="max-w-[16rem] whitespace-nowrap">
                      <span className="font-mono text-xs">{row.entity_type ?? "—"}</span>
                      {row.entity_gtfs_id && (
                        <span className="ml-1.5 font-mono text-xs text-[var(--ui-text-muted)]" title={row.entity_gtfs_id}>
                          {row.entity_gtfs_id}
                        </span>
                      )}
                    </td>
                    <td className="max-w-[10rem] whitespace-nowrap">
                      {row.dataset_id !== null ? (
                        <Link
                          to={`/datasets/${row.dataset_id}`}
                          className="text-[var(--ui-accent)] hover:underline"
                        >
                          {row.dataset_name_snapshot ?? `#${row.dataset_id}`}
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="max-w-xl">
                      <span
                        className="block truncate"
                        title={[row.summary, row.diff].filter(Boolean).join("\n")}
                      >
                        {row.summary ?? ""}
                      </span>
                      {row.diff && (
                        <span
                          className="num block truncate font-mono text-xs text-[var(--ui-text-muted)]"
                          title={row.diff}
                        >
                          {row.diff}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center gap-2 text-sm">
            <button
              type="button"
              disabled={filters.page <= 1}
              onClick={() => update({ page: String(filters.page - 1) })}
              className="inline-flex items-center gap-1 rounded border border-[var(--ui-border)] px-2 py-1 hover:bg-[var(--ui-surface-subtle)]"
            >
              <Icon name="chevronLeft" size={14} />
              新しい記録
            </button>
            <span className="num text-xs text-[var(--ui-text-muted)]">
              {filters.page} ページ目
            </span>
            <button
              type="button"
              disabled={!log.data.has_more}
              onClick={() => update({ page: String(filters.page + 1) })}
              className="inline-flex items-center gap-1 rounded border border-[var(--ui-border)] px-2 py-1 hover:bg-[var(--ui-surface-subtle)]"
            >
              古い記録
              <Icon name="chevronRight" size={14} />
            </button>
          </div>
        </>
      )}
    </div>
  );
}
