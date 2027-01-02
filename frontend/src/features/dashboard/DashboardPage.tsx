import { useEffect, useState } from "react";
import { Link, Navigate, useSearchParams } from "react-router-dom";

import type { Project } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Icon } from "../../components/Icon";
import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap, referenceDetails } from "../../lib/errors";
import { disabledReason } from "../../lib/permissionReason";
import { usePermission } from "../auth/useAuth";
import { DatasetListPanel } from "../datasets/DatasetListPanel";
import {
  useCreateProject,
  useDeleteProject,
  useProjects,
  useSoloFreeProject,
} from "../projects/useProjects";

/**
 * ダッシュボード（S-02）。Project の一覧・作成・削除。
 *
 * M4 で Dataset 一覧が加わる。ここでは Project だけを扱う。
 *
 * 権限による出し分けは `usePermission` のみで行い、Role 文字列を見ない
 * （UI 設計 1-5）。
 */
export function DashboardPage() {
  const canManageProjects = usePermission("manage_projects");
  const projectReason = disabledReason("manage_projects", canManageProjects);
  // **確定した検索・ページを履歴へ残す。** 入力中の文字は下書きに持ち、
  // Enter / 検索ボタンで確定する。戻る・進むで URL と入力欄が一致する。
  const [searchParams, setSearchParams] = useSearchParams();
  const page = Number(searchParams.get("page") ?? "1");
  const keyword = searchParams.get("q") ?? "";
  const [searchDraft, setSearchDraft] = useState(keyword);
  useEffect(() => {
    setSearchDraft(keyword);
  }, [keyword]);
  const commitKeyword = (next: string = searchDraft) => {
    const params = new URLSearchParams(searchParams);
    const trimmed = next.trim();
    if (trimmed) params.set("q", trimmed);
    else params.delete("q");
    params.set("page", "1");
    setSearchDraft(trimmed);
    if (params.toString() === searchParams.toString()) return;
    setSearchParams(params);
  };
  const setPage = (next: number) => {
    const params = new URLSearchParams(searchParams);
    params.set("page", String(next));
    setSearchParams(params);
  };
  const [creating, setCreating] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Project | null>(null);

  // **Free プランの 1 人利用者には「プロジェクト」を見せない。** その Project
  // の Dataset 一覧（= ProjectDetailPage）へそのまま送る（設計書 E-11）。
  const solo = useSoloFreeProject();

  const projects = useProjects({ page, pageSize: 20, q: keyword || undefined });
  // **「+ 新規 GTFS」はどこかの Project で Dataset を作れれば入れる。**
  // グローバルな `usePermission("manage_datasets")` はシステム管理者かどうか
  // しか見ておらず、Project 内ロール（owner 等）を反映しない（設計書 E-11）。
  // このページの一覧は `page` で絞った 1 ページぶんしか無いため、判定が
  // 「今のページに権限のある Project が無い」だけになりうる点は許容する
  // （入口の有効/無効の目安であり、実際の可否はウィザード側で再検証する）。
  const canManageDatasets =
    canManageProjects ||
    (projects.data?.items.some((item) => item.permissions.manage_datasets) ?? false);
  const datasetReason = disabledReason("manage_datasets", canManageDatasets);
  const toast = useToast();

  if (solo.project) {
    return <Navigate to={`/projects/${solo.project.id}`} replace />;
  }

  return (
    <div className="dashboard-page">
      <div className="page-heading flex flex-wrap items-center gap-3">
        <div className="mr-auto">
          <h1 className="text-2xl font-semibold tracking-tight">プロジェクト</h1>
          <p className="mt-0.5 text-sm text-[var(--ui-text-muted)]">
            事業者や案件ごとに GTFS の Dataset をまとめます。
          </p>
        </div>
        {/* 権限が無くても入口は見せ、理由を伝える（lib/permissionReason.ts） */}
        {canManageDatasets ? (
          <Link
            to="/new"
            className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)]"
          >
            + 新規 GTFS
          </Link>
        ) : (
          <span
            title={datasetReason ?? ""}
            className="cursor-not-allowed rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white opacity-40"
          >
            + 新規 GTFS
          </span>
        )}
        {canManageProjects ? (
          <button
            type="button"
            onClick={() => setCreating(true)}
            className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] bg-[var(--ui-surface)] px-3 py-1.5 text-sm font-medium text-[var(--ui-text)] hover:bg-[var(--ui-surface-subtle)]"
            title="プロジェクトの器だけを作ります（GTFS の取り込みまで行うなら「+ 新規 GTFS」）"
          >
            + プロジェクトのみ
          </button>
        ) : (
          <span
            title={projectReason ?? ""}
            className="cursor-not-allowed rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] bg-[var(--ui-surface)] px-3 py-1.5 text-sm font-medium text-[var(--ui-text)] opacity-40"
          >
            + プロジェクトのみ
          </span>
        )}
      </div>

      <form
        className="mt-6 flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          commitKeyword();
        }}
      >
        <label htmlFor="project-search" className="sr-only">
          プロジェクトを検索
        </label>
        <input
          id="project-search"
          type="search"
          placeholder="名称・説明で検索"
          value={searchDraft}
          onChange={(event) => setSearchDraft(event.target.value)}
          className="w-full max-w-xs rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm"
        />
        <button
          type="submit"
          className="rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
        >
          検索
        </button>
        {(keyword !== "" || searchDraft !== "") && (
          <button
            type="button"
            onClick={() => {
              setSearchDraft("");
              commitKeyword("");
            }}
            className="rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
          >
            検索を解除
          </button>
        )}
      </form>

      <div className="project-table mt-4 overflow-x-auto rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] bg-[var(--ui-surface)]">
        {projects.isPending ? (
          <TableSkeleton />
        ) : projects.isError ? (
          <ErrorState error={projects.error} onRetry={() => void projects.refetch()} />
        ) : projects.data.items.length === 0 ? (
          <EmptyState hasKeyword={keyword !== ""} canCreate={canManageProjects} />
        ) : (
          <table className="w-full text-sm">
            <thead className="border-b border-[var(--ui-border)] text-left text-xs text-[var(--ui-text-muted)]">
              <tr>
                <th className="px-3 py-2 font-medium">名称</th>
                <th className="px-3 py-2 font-medium">説明</th>
                <th className="px-3 py-2 font-medium">作成者</th>
                <th className="px-3 py-2 font-medium">更新</th>
                <th className="px-3 py-2">
                  <span className="sr-only">操作</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {projects.data.items.map((project) => (
                <tr
                  key={project.id}
                  className="border-b border-[var(--ui-border)] last:border-0"
                >
                  <td className="px-3 py-2 font-medium">
                    {/* Project 名から詳細（Dataset の作成・一覧）へ入る */}
                    <Link
                      to={`/projects/${project.id}`}
                      className="text-[var(--ui-accent)] hover:underline"
                    >
                      {project.name}
                    </Link>
                  </td>
                  <td className="max-w-md truncate px-3 py-2 text-[var(--ui-text-muted)]">
                    {project.description ?? "—"}
                  </td>
                  <td className="px-3 py-2 text-[var(--ui-text-muted)]">
                    {project.created_by?.username ?? "—"}
                  </td>
                  <td className="tabular px-3 py-2 text-xs text-[var(--ui-text-muted)]">
                    {formatDateTime(project.updated_at)}
                  </td>
                  <td className="px-3 py-2 text-right">
                    <button
                      type="button"
                      onClick={() => setDeleteTarget(project)}
                      disabled={projectReason !== null}
                      title={projectReason ?? "Dataset が残っている場合は削除できません"}
                      className="rounded px-2 py-1 text-xs text-[var(--state-error-text)] hover:bg-[var(--state-error-bg)] disabled:opacity-40"
                    >
                      削除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {projects.data && projects.data.items.length > 0 && (
        <Paginator
          page={projects.data.page}
          total={projects.data.total}
          pageSize={projects.data.page_size}
          hasMore={projects.data.has_more}
          onChange={setPage}
        />
      )}

      {creating && (
        <CreateProjectDialog
          onClose={() => setCreating(false)}
          onCreated={(name) => {
            setCreating(false);
            toast.showSuccess("プロジェクトを作成しました", name);
          }}
        />
      )}

      {deleteTarget && (
        <DeleteProjectDialog
          project={deleteTarget}
          onClose={() => setDeleteTarget(null)}
          onDeleted={(name) => {
            setDeleteTarget(null);
            toast.showSuccess("プロジェクトを削除しました", name);
          }}
        />
      )}

      {/* Dataset は作業の入口なので、Project を辿らずに直接開けるようにする */}
      <DatasetListPanel />
    </div>
  );
}

// -----------------------------------------------------------------------------
function TableSkeleton() {
  // 300ms 未満のちらつきを避けるため、スケルトンは表の骨格だけを出す
  // （UI 設計 1-7）。
  return (
    <div className="animate-pulse p-3">
      {[0, 1, 2].map((row) => (
        <div key={row} className="mb-2 h-6 rounded bg-[var(--state-neutral-bg)]" />
      ))}
    </div>
  );
}

function ErrorState({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const display = describeError(error);
  return (
    <div className="px-4 py-8 text-center">
      <p className="text-sm font-medium text-[var(--state-error-text)]">{display.title}</p>
      <p className="mt-1 text-sm text-[var(--ui-text-muted)]">{display.message}</p>
      {display.requestId && (
        <p className="tabular mt-1 text-xs text-[var(--ui-text-muted)]">リクエスト ID: {display.requestId}</p>
      )}
      <button
        type="button"
        onClick={onRetry}
        className="mt-3 rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
      >
        再試行
      </button>
    </div>
  );
}

function EmptyState({ hasKeyword, canCreate }: { hasKeyword: boolean; canCreate: boolean }) {
  return (
    <div className="px-4 py-10 text-center">
      <p className="text-sm text-[var(--ui-text-muted)]">
        {hasKeyword ? "条件に一致するプロジェクトがありません。" : "プロジェクトがまだありません。"}
      </p>
      {/* **最初の一歩を提示する。** 何から始めるか分からない状態を作らない */}
      {!hasKeyword && canCreate && (
        <Link
          to="/new"
          className="mt-3 inline-block rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)]"
        >
          最初の GTFS を追加する
        </Link>
      )}
      {!hasKeyword && !canCreate && (
        <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
          作成には管理者権限が必要です。管理者に依頼してください。
        </p>
      )}
    </div>
  );
}

/**
 * ページャ（UI 設計 6-1）。
 *
 * `total` が null のときはページ番号を出さず「前へ / 次へ」だけにする。
 * 大規模テーブルでは総件数を数えられないため（API 設計 1-6）。
 */
function Paginator({
  page,
  total,
  pageSize,
  hasMore,
  onChange,
}: {
  page: number;
  total: number | null;
  pageSize: number;
  hasMore: boolean;
  onChange: (page: number) => void;
}) {
  const lastPage = total === null ? null : Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="mt-3 flex items-center justify-between text-sm">
      <p className="tabular text-xs text-[var(--ui-text-muted)]">
        {total === null
          ? `${(page - 1) * pageSize + 1} 件目から表示中`
          : `${total} 件中 ${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, total)} 件`}
      </p>
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => onChange(page - 1)}
          disabled={page <= 1}
          aria-label="前のページ"
          className="inline-flex items-center gap-1 rounded border border-[var(--ui-border)] px-2 py-1 text-xs"
        >
          <Icon name="chevronLeft" size={14} />
          前へ
        </button>
        {lastPage !== null && (
          <span className="tabular px-2 text-xs text-[var(--ui-text-muted)]">
            {page} / {lastPage}
          </span>
        )}
        <button
          type="button"
          onClick={() => onChange(page + 1)}
          disabled={!hasMore}
          aria-label="次のページ"
          className="inline-flex items-center gap-1 rounded border border-[var(--ui-border)] px-2 py-1 text-xs"
        >
          次へ
          <Icon name="chevronRight" size={14} />
        </button>
      </div>
    </div>
  );
}

function CreateProjectDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (name: string) => void;
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const create = useCreateProject();
  const toast = useToast();

  const display = create.error ? describeError(create.error) : null;
  const fieldMessages = fieldErrorMap(create.error);
  const inlineMessage =
    display && (display.presentation === "inline" || display.presentation === "dialog")
      ? display
      : null;

  const submit = () => {
    create.mutate(
      { name, description: description || null },
      {
        onSuccess: () => onCreated(name),
        onError: (error) => {
          // インライン表示するものはトーストに出さない（二重表示を避ける）
          toast.showError(error);
        },
      },
    );
  };

  return (
    <ConfirmDialog
      open
      title="新しいプロジェクト"
      confirmLabel="作成"
      busy={create.isPending}
      onConfirm={submit}
      onCancel={onClose}
    >
      <div className="flex flex-col gap-3">
        <div>
          <label htmlFor="new-project-name" className="block text-sm font-medium">
            名称 <span className="text-[var(--state-error-text)]">*</span>
          </label>
          <input
            id="new-project-name"
            type="text"
            required
            autoFocus
            value={name}
            onChange={(event) => setName(event.target.value)}
            className="mt-1 w-full rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm"
          />
          {fieldMessages.name && (
            <p className="mt-1 text-xs text-[var(--state-error-text)]">{fieldMessages.name}</p>
          )}
        </div>

        <div>
          <label htmlFor="new-project-description" className="block text-sm font-medium">
            説明
          </label>
          <textarea
            id="new-project-description"
            rows={3}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            className="mt-1 w-full rounded border border-[var(--ui-border)] px-2.5 py-1.5 text-sm"
          />
        </div>

        {inlineMessage && (
          <p
            role="alert"
            className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-3 py-2 text-xs text-[var(--state-error-text)]"
          >
            {inlineMessage.message}
          </p>
        )}
      </div>
    </ConfirmDialog>
  );
}

/**
 * 削除確認（UI 設計 1-6）。
 *
 * 409 REFERENCED が返ったら、参照元の件数をダイアログ内に展開する。
 * 「エラーです」で終わらせず、次に取るべき行動が分かる形にする。
 */
function DeleteProjectDialog({
  project,
  onClose,
  onDeleted,
}: {
  project: Project;
  onClose: () => void;
  onDeleted: (name: string) => void;
}) {
  const remove = useDeleteProject();
  const references = referenceDetails(remove.error);
  const display = remove.error ? describeError(remove.error) : null;

  return (
    <ConfirmDialog
      open
      title={`プロジェクト「${project.name}」を削除`}
      confirmLabel="削除"
      destructive
      busy={remove.isPending}
      disabledReason={
        references
          ? "Dataset が残っているため削除できません。先に Project 内の Dataset をすべて削除してください。"
          : null
      }
      onConfirm={() =>
        remove.mutate(
          { id: project.id, version: project.version },
          { onSuccess: () => onDeleted(project.name) },
        )
      }
      onCancel={onClose}
    >
      <p>この操作は取り消せません。</p>

      {references && (
        <table className="mt-3 w-full text-xs">
          <thead className="text-left text-[var(--ui-text-muted)]">
            <tr>
              <th className="py-1 font-medium">参照元</th>
              <th className="py-1 font-medium">件数</th>
            </tr>
          </thead>
          <tbody>
            {references.references.map((reference) => (
              <tr key={reference.table} className="border-t border-[var(--ui-border)]">
                <td className="tabular py-1">{reference.table}</td>
                <td className="tabular py-1">{reference.count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {display && !references && display.presentation !== "toast" && (
        <p
          role="alert"
          className="mt-3 rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-3 py-2 text-xs text-[var(--state-error-text)]"
        >
          {display.message}
        </p>
      )}
    </ConfirmDialog>
  );
}

function formatDateTime(iso: string): string {
  // 表示タイムゾーンはブラウザに任せる。サーバは常に UTC を返す
  // （API 設計 1-9）。
  return new Date(iso).toLocaleString("ja-JP", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
