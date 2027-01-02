import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";

import { ConfirmDialog } from "../../components/ConfirmDialog";
import { QueryError } from "../../components/QueryError";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { disabledReason } from "../../lib/permissionReason";
import { useDatasetSummary } from "../datasets/useDatasets";
import { RUNNING_STATUSES, useJobCompletionEffect } from "../jobs/useJobs";
import {
  ImportFailurePanel,
  ImportProgressPanel,
  ImportResultPanel,
  ImportSourceForm,
} from "./ImportPieces";
import { emptyImportSource, isSourceReady } from "./importSource";
import type { ImportSourceState } from "./importSource";
import {
  importResultOf,
  useCancelJob,
  useImportLimits,
  useJob,
  useRepositories,
  useRepositoryImport,
  useUploadImport,
  useUrlImport,
} from "./useImport";

/**
 * S-12 Import（UI 設計 13-1 / 要件9）。
 *
 * 画面として守っていることが 3 つある。
 *
 *   1. **投げる前に上限を見せる。** 512MB 超の ZIP を送ってから 413 で
 *      弾かれるのは待ち時間の無駄である
 *   2. **置き換えの影響を明示する。** `replace` は Dataset の GTFS を
 *      すべて消す。編集内容も消えるので、確認を挟む
 *   3. **完了しても黙って画面を変えない。** 版の判定・行数・Validation の
 *      件数を出してから、利用者に次の行き先を選ばせる（設計書 G-1）
 */
export function ImportPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const toast = useToast();

  const summary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canImport = summary.data?.dataset.permissions.import ?? false;
  const limits = useImportLimits();
  const repositories = useRepositories();
  const upload = useUploadImport(datasetId);
  const fromUrl = useUrlImport(datasetId);
  const fromRepository = useRepositoryImport(datasetId);
  const cancel = useCancelJob();

  const [source, setSource] = useState<ImportSourceState>(emptyImportSource);
  // **破壊的な全置換は既定で選ばない。** チェックを入れても確認ダイアログを挟む。
  // 既存の編集を残したいのにうっかり置き換える事故を防ぐ。
  const [replace, setReplace] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [jobId, setJobId] = useState<number | null>(null);

  // 進行中の取り込みがあれば、画面を開いた時点でそれを追う
  // （別のタブや CLI から始めた取り込みも見えるようにする）
  const runningImport = summary.data?.running_jobs.find((job) =>
    job.type.startsWith("IMPORT"),
  );
  useEffect(() => {
    if (jobId === null && runningImport !== undefined)
      setJobId(runningImport.id);
  }, [jobId, runningImport]);

  const job = useJob(jobId);
  // Import 完了時に Dataset 配下のキャッシュ（行数・テーブル・Validation）を捨てる
  useJobCompletionEffect(job.data ? [job.data] : undefined);
  const running =
    job.data !== undefined && RUNNING_STATUSES.has(job.data.status);
  const result = importResultOf(job.data);

  const readonly = summary.data?.dataset.is_readonly ?? false;
  const repository = repositories.data?.items[0] ?? null;
  // **「読み込み中」と「使えない」を区別する。**
  // `NewGtfsWizard.tsx` と同じ判定（詳しくはそちらのコメント参照）
  const repositoryReason = repositories.isPending
    ? "読み込み中…"
    : repositories.isError
      ? "リポジトリの情報を取得できませんでした。時間をおいて再度お試しください。"
      : repository === null
        ? "リポジトリからの取り込みは無効化されています"
        : !repository.available
          ? (repository.reason ?? "リポジトリからの取り込みは利用できません。")
          : null;
  const sending =
    upload.isPending || fromUrl.isPending || fromRepository.isPending;
  const canSubmit =
    canImport && !readonly && !running && isSourceReady(source, limits.data);

  const start = () => {
    setConfirmOpen(false);
    const onSuccess = (accepted: { job_id: number }) => {
      setJobId(accepted.job_id);
      toast.showSuccess(
        "取り込みを開始しました",
        "進行状況はこの画面で追えます。",
      );
    };
    const onError = (error: unknown) => toast.showError(error);

    if (source.source === "upload" && source.file !== null) {
      upload.mutate({ file: source.file, replace }, { onSuccess, onError });
    } else if (source.source === "url") {
      fromUrl.mutate(
        { url: source.url.trim(), replace },
        { onSuccess, onError },
      );
    } else if (
      source.source === "repository" &&
      source.feed !== null &&
      repository !== null
    ) {
      // **URL は送らない。** サーバが organization_id / feed_id から解決する
      fromRepository.mutate(
        {
          repository: repository.name,
          organization_id: source.feed.organization_id,
          feed_id: source.feed.feed_id,
          replace,
          revision_role: source.revisionRole,
          rid: source.rid,
        },
        { onSuccess, onError },
      );
    }
  };

  const submit = () => {
    // **全置換は確認を挟む。** 編集内容まで消えるため（要件16 の考え方）
    if (replace && (summary.data?.row_counts.stops ?? 0) > 0)
      setConfirmOpen(true);
    else start();
  };

  if (summary.isPending) {
    return (
      <div className="space-y-4">
        <BlockSkeleton lines={5} label="Dataset を読み込み中…" />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4 lg:min-h-[calc(100dvh-11.25rem)]">
      <header>
        <h1 className="text-lg font-semibold">GTFS を取り込む</h1>
        <p className="text-sm text-[var(--ui-text-muted)]">
          {summary.data?.dataset.name ?? `Dataset #${datasetId}`}
        </p>
      </header>

      {/* Dataset の情報が取れないと、置き換えの影響（行数）も判断できない */}
      {summary.isError && (
        <QueryError
          message="Dataset の情報を取得できませんでした。"
          error={summary.error}
          onRetry={() => void summary.refetch()}
        />
      )}

      {!canImport && (
        <p className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-sm bg-[var(--ui-surface)]">
          取り込みの権限がありません（Project の編集者以上が必要です）。
        </p>
      )}
      {readonly && (
        <p className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-sm bg-[var(--ui-surface)]">
          この Dataset は読み取り専用です。取り込みはできません。
        </p>
      )}

      {/* --- 進行中 / 結果 ------------------------------------------------- */}
      {running && job.data && (
        <ImportProgressPanel
          job={job.data}
          canceling={cancel.isPending}
          // 中止はサーバが EDIT_GTFS を求める（`jobs.cancel_job`）
          cancelDisabledReason={disabledReason(
            "edit_gtfs",
            summary.data?.dataset.permissions.edit_gtfs ?? false,
          )}
          onCancel={() =>
            cancel.mutate(job.data.id, {
              onSuccess: () => toast.showSuccess("中止を要求しました"),
              onError: (error) => toast.showError(error),
            })
          }
        />
      )}

      {result !== null && (
        <ImportResultPanel datasetId={datasetId} result={result} />
      )}

      {job.data?.status === "failed" && <ImportFailurePanel job={job.data} />}

      {job.data?.status === "canceled" && (
        <p className="rounded border border-[var(--state-warning-border)] bg-[var(--state-warning-bg)] px-3 py-2 text-sm text-[var(--state-warning-text)]">
          取り込みを中止しました。
        </p>
      )}

      {/* --- フォーム ------------------------------------------------------ */}
      <section className="flex flex-1 flex-col rounded border border-[var(--ui-border)] p-4">
        <ImportSourceForm
          state={source}
          onChange={setSource}
          limits={limits.data}
          repository={repository}
          repositoryReason={repositoryReason}
          disabled={!canImport || readonly || running}
        />

        {/* --- 置き換え ---------------------------------------------------- */}
        <label
          className={`mt-4 flex items-start gap-2 rounded-[var(--radius-card)] border px-3 py-2.5 text-sm ${
            replace
              ? "border-[var(--state-warning-border)] bg-[var(--state-warning-bg)] text-[var(--state-warning-text)]"
              : "border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] text-[var(--ui-text)]"
          }`}
        >
          <input
            type="checkbox"
            checked={replace}
            onChange={(event) => setReplace(event.target.checked)}
            disabled={!canImport || readonly || running}
            className="mt-0.5"
          />
          <span className="min-w-0 flex-1">
            <span className="font-medium">既存の GTFS データを置き換える</span>
            <span
              className={`block text-xs ${
                replace ? "text-[var(--state-warning-text)]" : "text-[var(--ui-text-muted)]"
              }`}
            >
              {replace
                ? "この Dataset の GTFS データはすべて削除されます（画面で行った編集も失われます）。"
                : "既存データを残したまま追記します。同じ ID があると重複エラーになります。"}
            </span>
            {replace && (
              <span className="mt-2 block border-t border-[var(--state-warning-border)] pt-2 text-xs">
                置換対象:{" "}
                {Object.entries(summary.data?.row_counts ?? {})
                  .filter(([, count]) => count > 0)
                  .sort(([, a], [, b]) => b - a)
                  .slice(0, 5)
                  .map(([table, count]) => `${table} ${count.toLocaleString()} 行`)
                  .join(" / ") || "既存データなし"}
                {Object.values(summary.data?.row_counts ?? {}).filter((count) => count > 0).length >
                  5 && " ほか"}
              </span>
            )}
          </span>
        </label>

        <div className="mt-4 flex items-center border-t border-[var(--ui-border)] pt-3">
          <button
            type="button"
            onClick={submit}
            disabled={!canSubmit || sending}
            className="ml-auto rounded bg-[var(--ui-accent)] px-4 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
          >
            {sending ? "送信中…" : "取り込む"}
          </button>
        </div>
      </section>

      {confirmOpen && (
        <ConfirmDialog
          open
          title="既存の GTFS データを置き換えますか"
          confirmLabel="置き換えて取り込む"
          destructive
          onCancel={() => setConfirmOpen(false)}
          onConfirm={start}
        >
          <p>
            この Dataset の GTFS データ（停留所{" "}
            {(summary.data?.row_counts.stops ?? 0).toLocaleString()} 件、便{" "}
            {(summary.data?.row_counts.trips ?? 0).toLocaleString()}{" "}
            件など）をすべて削除して から取り込みます。
          </p>
          <p className="mt-2">
            <strong>
              画面で行った編集（読み仮名・時刻・形状など）も失われます。
            </strong>
            残したい場合は先に Export してください。
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}
