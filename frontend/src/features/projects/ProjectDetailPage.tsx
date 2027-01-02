import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "../../api/client";
import { InlineRename } from "../../components/InlineRename";
import { ListSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { disabledReason } from "../../lib/permissionReason";
import { usePermission } from "../auth/useAuth";
import {
  DATASET_STATUS_BADGES,
  DATASET_STATUS_LABELS,
  REVISION_ROLE_BADGES,
  REVISION_ROLE_LABELS,
} from "../datasets/datasetStatus";
import type { Dataset, Project, ProjectPlan } from "../../api/types";
import { Breadcrumbs } from "../../components/Breadcrumbs";
import { Icon } from "../../components/Icon";
import { formatAbsoluteDateTime, formatRelativeTime } from "../../lib/dateUtils";
import { CopyDatasetDialog } from "../datasets/CopyDatasetDialog";
import { DeleteDatasetDialog } from "../datasets/DeleteDatasetDialog";
import { useDatasetSummary, useDatasets } from "../datasets/useDatasets";
import { GisLayersCard } from "../gis-layers/GisLayersCard";
import { AgencyProfileCard } from "./AgencyProfileCard";
import { ProjectMembersCard } from "./ProjectMembersCard";
import { useProject, useSoloFreeProject, useUpdateProject } from "./useProjects";

/** 料金プラン(free/basic)の表示（複数事業者対応）。 */
const PLAN_LABELS: Record<ProjectPlan, string> = { free: "Free", basic: "Basic" };
const PLAN_BADGES: Record<ProjectPlan, string> = {
  free: "bg-[var(--state-neutral-bg)] text-[var(--ui-text)] bg-[var(--ui-surface-subtle)]",
  basic: "bg-[var(--state-success-bg)] text-[var(--state-success-text)]",
};

/**
 * プランバッジ。**システム管理者だけが変更できる**（Project の作成・削除と
 * 同じ権限）。それ以外の人には現在のプランを表示するだけにする。
 */
function PlanBadge({ project, canEdit }: { project: Project; canEdit: boolean }) {
  const updateProject = useUpdateProject();
  const toast = useToast();

  if (!canEdit) {
    return (
      <span className={`rounded px-1.5 py-0.5 text-xs ${PLAN_BADGES[project.plan]}`}>
        {PLAN_LABELS[project.plan]}
      </span>
    );
  }

  return (
    <select
      value={project.plan}
      disabled={updateProject.isPending}
      aria-label="料金プラン"
      onChange={(event) =>
        updateProject.mutate(
          {
            id: project.id,
            version: project.version,
            plan: event.target.value as ProjectPlan,
          },
          {
            onSuccess: () => toast.showSuccess("プランを変更しました"),
            onError: (error) => toast.showError(error),
          },
        )
      }
      className={`rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-xs disabled:opacity-50 ${PLAN_BADGES[project.plan]}`}
    >
      {(Object.keys(PLAN_LABELS) as ProjectPlan[]).map((plan) => (
        <option key={plan} value={plan}>
          {PLAN_LABELS[plan]}
        </option>
      ))}
    </select>
  );
}

function QualitySummary({ datasetId }: { datasetId: number }) {
  const summary = useDatasetSummary(datasetId);
  if (summary.isPending) {
    return <span className="text-xs text-[var(--ui-text-muted)]">確認中…</span>;
  }
  const validation = summary.data?.validation;
  if (!validation || validation.latest_run_id === null) {
    return <span className="text-xs text-[var(--ui-text-muted)]">未検証</span>;
  }
  const clean = validation.error_count === 0 && validation.warning_count === 0;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5 text-xs">
      <span className={validation.error_count > 0 ? "state-error font-semibold" : "state-muted"}>
        ERROR <span className="num">{validation.error_count.toLocaleString()}</span>
      </span>
      <span
        className={validation.warning_count > 0 ? "state-warning font-semibold" : "state-muted"}
      >
        WARNING <span className="num">{validation.warning_count.toLocaleString()}</span>
      </span>
      {clean && <span className="badge badge-success">問題なし</span>}
    </span>
  );
}

function DatasetCard({
  dataset,
  canManageDatasets,
  datasetReason,
  onCopy,
  onDelete,
}: {
  dataset: Dataset;
  canManageDatasets: boolean;
  datasetReason: string | null;
  onCopy: (dataset: Dataset) => void;
  onDelete: (dataset: Dataset) => void;
}) {
  const rows = Object.values(dataset.row_counts).reduce((total, count) => total + count, 0);
  return (
    <li className="app-card flex min-w-0 flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Link
          to={`/datasets/${dataset.id}`}
          className="text-base font-semibold text-[var(--ui-text)] hover:text-[var(--ui-accent)] hover:underline"
        >
          {dataset.name}
        </Link>
        <span className={DATASET_STATUS_BADGES[dataset.status] ?? DATASET_STATUS_BADGES.created}>
          {DATASET_STATUS_LABELS[dataset.status] ?? dataset.status}
        </span>
        {dataset.gtfs_jp_version && (
          <span className="badge badge-neutral">{dataset.gtfs_jp_version}</span>
        )}
        {dataset.revision_role && (
          <span className={REVISION_ROLE_BADGES[dataset.revision_role]}>
            {REVISION_ROLE_LABELS[dataset.revision_role]}
          </span>
        )}
        <span className="num ml-auto text-xs text-[var(--ui-text-muted)]">
          {rows > 0 ? `${rows.toLocaleString()} 行` : "未取り込み"}
        </span>
      </div>

      <dl className="grid gap-3 text-xs sm:grid-cols-3">
        <div>
          <dt className="text-[11px] font-semibold text-[var(--ui-text-muted)]">更新</dt>
          <dd className="mt-0.5">
            <time dateTime={dataset.updated_at} title={formatAbsoluteDateTime(dataset.updated_at)}>
              {formatRelativeTime(dataset.updated_at)}
            </time>
            <span className="block text-[11px] text-[var(--ui-text-muted)]">
              {formatAbsoluteDateTime(dataset.updated_at)}
            </span>
          </dd>
        </div>
        <div>
          <dt className="text-[11px] font-semibold text-[var(--ui-text-muted)]">有効期間</dt>
          <dd className="num mt-0.5">
            {dataset.feed_start_date || dataset.feed_end_date
              ? `${dataset.feed_start_date ?? "—"} 〜 ${dataset.feed_end_date ?? "—"}`
              : "—"}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] font-semibold text-[var(--ui-text-muted)]">品質状態</dt>
          <dd className="mt-0.5">
            <QualitySummary datasetId={dataset.id} />
          </dd>
        </div>
      </dl>

      <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-[var(--ui-border)] pt-3">
        {rows > 0 && (
          <Link
            to={`/datasets/${dataset.id}/validation`}
            className="rounded border border-[var(--ui-border)] px-2.5 py-1 text-xs hover:bg-[var(--ui-surface-subtle)]"
          >
            品質チェック
          </Link>
        )}
        <Link
          to={`/datasets/${dataset.id}/import`}
          className="rounded border border-[var(--ui-border)] px-2.5 py-1 text-xs hover:bg-[var(--ui-surface-subtle)]"
        >
          {rows > 0 ? "取り込み" : "GTFS を取り込む"}
        </Link>
        {rows > 0 && (
          <button
            type="button"
            onClick={() => onCopy(dataset)}
            disabled={!canManageDatasets}
            title={
              datasetReason ??
              "この Dataset をひな形に新しい Dataset を作ります（改正時に使います）"
            }
            className="rounded border border-[var(--ui-border)] px-2.5 py-1 text-xs hover:bg-[var(--ui-surface-subtle)]"
          >
            複製
          </button>
        )}
        <button
          type="button"
          onClick={() => onDelete(dataset)}
          disabled={!canManageDatasets}
          title={datasetReason ?? "この Dataset と配下のデータをすべて削除します"}
          className="ml-auto rounded border border-[var(--state-error-border)] px-2.5 py-1 text-xs text-[var(--state-error-text)] hover:bg-[var(--state-error-bg)]"
        >
          削除
        </button>
      </div>
    </li>
  );
}

/**
 * S-03 Project 詳細（UI 設計 3章 / 要件5）。
 *
 * **Dataset を作る場所をここに置く。** Project は「事業者や案件」で、その中に
 * ダイヤ改正ごとの Dataset が並ぶ。作成の入口が Project の文脈にあるほうが、
 * どこに作るのかを間違えにくい。
 */
export function ProjectDetailPage() {
  const params = useParams<{ pid: string }>();
  const projectId = Number(params.pid);
  // メンバー管理は v1 ではシステム管理者限定（設計書 E-11）。権限が無い人に
  // 見せても 403 になるだけなので、ナビ項目と同じくカードごと非表示にする
  const canManageProjects = usePermission("manage_projects");
  // **Free プランの 1 人利用者には「プロジェクト」を意識させない。** ここが
  // その Dataset 中心の入口になる場合、パンくず・名前変更・プランバッジを
  // 出さない（`DashboardPage` からそのままここへ送られてくる）
  const solo = useSoloFreeProject();
  const isSoloHome = solo.project?.id === projectId;

  const project = useProject(projectId);
  // **この Project の中での実効権限を見る。** グローバルな `usePermission()`
  // はシステム管理者かどうかしか見ておらず、Project 内ロール（owner 等）を
  // 反映しない(設計書 E-11)。データ取得前は「押せない」側に倒す
  const canManageDatasets = project.data?.permissions.manage_datasets ?? false;
  const datasetReason = disabledReason("manage_datasets", canManageDatasets);
  const updateProject = useUpdateProject();
  const datasets = useDatasets({ projectId, pageSize: 50 });
  // **改正のたびに全部を打ち直させない**ための入口（設計書 E-11）
  const [copySource, setCopySource] = useState<Dataset | null>(null);
  const [deleteSource, setDeleteSource] = useState<Dataset | null>(null);

  // Dataset が 0 件でも名前を出せるように Project 自体を引く
  const projectName = project.data?.name ?? `Project #${projectId}`;

  if (project.isError || datasets.isError) {
    const error = project.error ?? datasets.error;
    return (
      <div className="space-y-2">
        <p className="text-sm text-[var(--state-error-text)]">
          {ApiError.is(error)
            ? describeError(error).message
            : "プロジェクトを読み込めませんでした。"}
        </p>
        <Link
          to="/"
          className="text-sm text-[var(--ui-accent)] hover:underline"
        >
          プロジェクト一覧へ
        </Link>
      </div>
    );
  }

  const items = [...(datasets.data?.items ?? [])].sort(
    (a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
  );

  return (
    <div className="space-y-4">
      {!isSoloHome && (
        <Breadcrumbs
          items={[
            { label: "プロジェクト", to: "/dashboard" },
            { label: projectName },
          ]}
        />
      )}

      <header className="flex flex-wrap items-baseline gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold">
            {isSoloHome ? (
              <span className="flex flex-wrap items-baseline gap-2">
                <span>{project.data?.name ?? "プロジェクトを読み込み中…"}</span>
                {/* 単独利用でも、どのプロジェクトのデータかを常に読めるようにする */}
                <span className="text-sm font-normal text-[var(--ui-text)]">
                  GTFS データセット
                </span>
              </span>
            ) : project.data ? (
              <InlineRename
                value={project.data.name}
                disabledReason={disabledReason("edit_gtfs", project.data.permissions.edit_gtfs)}
                ariaLabel="プロジェクト名を変更する"
                onSave={(name) =>
                  updateProject.mutateAsync({
                    id: projectId,
                    version: project.data.version,
                    name,
                  })
                }
              />
            ) : (
              projectName
            )}
            {!isSoloHome && project.data && (
              <PlanBadge project={project.data} canEdit={canManageProjects} />
            )}
          </h1>
          <p className="text-sm text-[var(--ui-text-muted)]">
            {project.data?.description ||
              "Dataset をダイヤ改正や提出回ごとに 1 つ作ります。"}
          </p>
        </div>
        <div className="ml-auto flex items-center gap-2">
          {/* **監査ログは `view_audit` を持つ Project メンバーだけ**（システム管理者も
              メンバーでなければ見られない）。権限の無い人には入口を出さない
              （メンバー管理と同じ作法。並べても行き先が増えるだけ） */}
          {project.data?.permissions.view_audit && (
            <Link
              to={`/projects/${projectId}/audit-log`}
              className="inline-flex items-center gap-1.5 rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
            >
              <Icon name="history" size={14} />
              変更履歴（監査ログ）
            </Link>
          )}
          {canManageDatasets ? (
            <Link
              to={`/new?project=${projectId}`}
              className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)]"
            >
              + 新規 Dataset
            </Link>
          ) : (
            <span
              title={datasetReason ?? ""}
              className="cursor-not-allowed rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white opacity-40"
            >
              + 新規 Dataset
            </span>
          )}
        </div>
      </header>

      {/* **繰り返し入力を減らす場所。** 会社概要は Dataset ごとに打ち直す値では
          ないので、Project の文脈に置く（設計書 E-10） */}
      <AgencyProfileCard
        projectId={projectId}
        canEdit={project.data?.permissions.edit_gtfs ?? false}
      />

      {/* Basicプランでのみ意味を持つ機能(役割とは独立の軸)。free では
          カードごと出さない — 無効化して理由を出すより、機能自体が
          無いプランであることが伝わる（プラン変更の入口は上のバッジ）。 */}
      {project.data?.plan_features.gis_analysis && (
        <GisLayersCard
          projectId={projectId}
          canEdit={project.data?.permissions.edit_gtfs ?? false}
        />
      )}

      {canManageProjects && <ProjectMembersCard projectId={projectId} />}

      {datasets.isPending && <ListSkeleton rows={4} label="Dataset 一覧を読み込み中…" />}

      {!datasets.isPending && items.length === 0 && (
        <div className="rounded border border-[var(--ui-border)] px-4 py-8 text-center">
          <p className="text-sm text-[var(--ui-text-muted)]">
            まだ Dataset がありません。
          </p>
          {canManageDatasets ? (
            <Link
              to={`/new?project=${projectId}`}
              className="mt-2 inline-block rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)]"
            >
              最初の Dataset を作る
            </Link>
          ) : (
            <p className="mt-1 text-xs text-[var(--ui-text-muted)]">{datasetReason}</p>
          )}
        </div>
      )}

      {copySource && (
        <CopyDatasetDialog
          source={copySource}
          open={copySource !== null}
          onClose={() => setCopySource(null)}
        />
      )}

      {deleteSource && (
        <DeleteDatasetDialog
          dataset={deleteSource}
          open={deleteSource !== null}
          onClose={() => setDeleteSource(null)}
          onDeleted={() => {
            setDeleteSource(null);
            // **キャッシュの無効化だけに頼らない。** この画面にいる間に
            // 消したので、一覧をその場で確実に取り直す
            void datasets.refetch();
          }}
        />
      )}

      {items.length > 0 && (
        <ul className="grid gap-4 lg:grid-cols-2">
          {items.map((dataset) => (
            <DatasetCard
              key={dataset.id}
              dataset={dataset}
              canManageDatasets={canManageDatasets}
              datasetReason={datasetReason}
              onCopy={setCopySource}
              onDelete={setDeleteSource}
            />
          ))}
        </ul>
      )}
      <aside className="rounded-xl border border-[var(--ui-border)] p-4">
        <Link to="/manual" className="text-sm font-medium text-[var(--ui-accent)] underline">
          データセットの取り込み・編集・出力の使い方
        </Link>
      </aside>
    </div>
  );
}
