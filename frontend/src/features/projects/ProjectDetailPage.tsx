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
import { CopyDatasetDialog } from "../datasets/CopyDatasetDialog";
import { DeleteDatasetDialog } from "../datasets/DeleteDatasetDialog";
import { useDatasets } from "../datasets/useDatasets";
import { GisLayersCard } from "../gis-layers/GisLayersCard";
import { AgencyProfileCard } from "./AgencyProfileCard";
import { ProjectMembersCard } from "./ProjectMembersCard";
import { useProject, useSoloFreeProject, useUpdateProject } from "./useProjects";

/** 料金プラン(free/basic)の表示（複数事業者対応）。 */
const PLAN_LABELS: Record<ProjectPlan, string> = { free: "Free", basic: "Basic" };
const PLAN_BADGES: Record<ProjectPlan, string> = {
  free: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  basic: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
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
      className={`rounded border border-slate-300 px-1.5 py-0.5 text-xs disabled:opacity-50 dark:border-slate-600 dark:bg-slate-950 ${PLAN_BADGES[project.plan]}`}
    >
      {(Object.keys(PLAN_LABELS) as ProjectPlan[]).map((plan) => (
        <option key={plan} value={plan}>
          {PLAN_LABELS[plan]}
        </option>
      ))}
    </select>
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
        <p className="text-sm text-rose-700 dark:text-rose-400">
          {ApiError.is(error)
            ? describeError(error).message
            : "プロジェクトを読み込めませんでした。"}
        </p>
        <Link
          to="/"
          className="text-sm text-sky-700 hover:underline dark:text-sky-400"
        >
          プロジェクト一覧へ
        </Link>
      </div>
    );
  }

  const items = datasets.data?.items ?? [];

  return (
    <div className="space-y-4">
      {!isSoloHome && (
        <nav className="text-xs text-slate-500 dark:text-slate-400">
          <Link to="/" className="hover:underline">
            プロジェクト
          </Link>
          <span className="mx-1">/</span>
          <span>{projectName}</span>
        </nav>
      )}

      <header className="flex flex-wrap items-baseline gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold">
            {isSoloHome ? (
              <span className="flex flex-wrap items-baseline gap-2">
                <span>{project.data?.name ?? "プロジェクトを読み込み中…"}</span>
                {/* 単独利用でも、どのプロジェクトのデータかを常に読めるようにする */}
                <span className="text-sm font-normal text-slate-700 dark:text-slate-300">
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
          <p className="text-sm text-slate-500 dark:text-slate-400">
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
              className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              監査ログ
            </Link>
          )}
          {canManageDatasets ? (
            <Link
              to={`/new?project=${projectId}`}
              className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700"
            >
              + 新規 Dataset
            </Link>
          ) : (
            <span
              title={datasetReason ?? ""}
              className="cursor-not-allowed rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white opacity-40"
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
        <div className="rounded border border-slate-200 px-4 py-8 text-center dark:border-slate-800">
          <p className="text-sm text-slate-600 dark:text-slate-400">
            まだ Dataset がありません。
          </p>
          {canManageDatasets ? (
            <Link
              to={`/new?project=${projectId}`}
              className="mt-2 inline-block rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700"
            >
              最初の Dataset を作る
            </Link>
          ) : (
            <p className="mt-1 text-xs text-slate-500">{datasetReason}</p>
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
        <ul className="grid gap-3 lg:grid-cols-2">
          {items.map((dataset) => {
            const rows = Object.values(dataset.row_counts).reduce(
              (total, count) => total + count,
              0,
            );
            return (
              <li
                key={dataset.id}
                className="flex min-w-0 flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900"
              >
                <Link
                  to={`/datasets/${dataset.id}`}
                  className="text-base font-semibold text-sky-800 hover:underline dark:text-sky-300"
                >
                  {dataset.name}
                </Link>
                <span
                  className={`rounded px-1.5 py-0.5 text-xs ${
                    DATASET_STATUS_BADGES[dataset.status] ??
                    DATASET_STATUS_BADGES.created
                  }`}
                >
                  {DATASET_STATUS_LABELS[dataset.status] ?? dataset.status}
                </span>
                {dataset.gtfs_jp_version && (
                  <span className="text-xs text-slate-500">
                    {dataset.gtfs_jp_version}
                  </span>
                )}
                {dataset.revision_role && (
                  <span
                    className={`rounded px-1.5 py-0.5 text-xs ${
                      REVISION_ROLE_BADGES[dataset.revision_role]
                    }`}
                  >
                    {REVISION_ROLE_LABELS[dataset.revision_role]}
                  </span>
                )}
                <span className="ml-auto text-xs tabular-nums text-slate-500">
                  {rows > 0 ? `${rows.toLocaleString()} 行` : "未取り込み"}
                </span>
                <dl className="flex w-full flex-wrap gap-x-4 gap-y-1 text-sm text-slate-700 dark:text-slate-300">
                  <div className="flex gap-2">
                    <dt>更新日</dt>
                    <dd><time dateTime={dataset.updated_at}>
                      {new Date(dataset.updated_at).toLocaleDateString("ja-JP", { timeZone: "Asia/Tokyo" })}
                    </time></dd>
                  </div>
                  {(dataset.feed_start_date || dataset.feed_end_date) && (
                    <div className="flex flex-wrap gap-2">
                      <dt>有効期間</dt>
                      <dd>{dataset.feed_start_date ?? "—"} 〜 {dataset.feed_end_date ?? "—"}</dd>
                    </div>
                  )}
                </dl>
                {rows > 0 && (
                  <Link to={"/datasets/" + dataset.id + "/validation"}
                    className="rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700">
                    品質チェック
                  </Link>
                )}
                {/* **未取り込みの Dataset は取り込みへ誘導する。** 空の箱を
                    開いても何も無く、次の操作が分からないため */}
                <Link
                  to={`/datasets/${dataset.id}/import`}
                  className="rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  {rows > 0 ? "取り込み" : "GTFS を取り込む"}
                </Link>
                {/* **前回の改正をひな形にする。** 中身のある Dataset にだけ出す
                    （空の Dataset を複製しても得るものが無い） */}
                {rows > 0 && (
                  <button
                    type="button"
                    onClick={() => setCopySource(dataset)}
                    disabled={!canManageDatasets}
                    title={
                      datasetReason ??
                      "この Dataset をひな形に新しい Dataset を作ります（改正時に使います）"
                    }
                    className="rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-50 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    複製
                  </button>
                )}
                {/* **削除は取り消せない。** 確認ダイアログ側で Dataset 名の
                    入力を求める（誤操作対策）。ボタン自体は他の操作と
                    並べるが、色で区別する */}
                <button
                  type="button"
                  onClick={() => setDeleteSource(dataset)}
                  disabled={!canManageDatasets}
                  title={
                    datasetReason ??
                    "この Dataset と配下のデータをすべて削除します"
                  }
                  className="rounded border border-slate-300 px-2 py-1 text-sm hover:bg-slate-50 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  削除
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <aside className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <Link to="/manual" className="text-sm font-medium text-sky-800 underline dark:text-sky-300">
          データセットの取り込み・編集・出力の使い方
        </Link>
      </aside>
    </div>
  );
}
