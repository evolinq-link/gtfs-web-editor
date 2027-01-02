import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api } from "../../api/client";
import { QueryError } from "../../components/QueryError";
import { ListSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { useI18n } from "../../i18n/context";
import type { MessageKey } from "../../i18n/context";
import { describeError } from "../../lib/errors";
import { disabledReason } from "../../lib/permissionReason";
import { queryKeys } from "../../lib/queryKeys";
import { useInitialChoice } from "../../lib/useInitialChoice";
import { useDatasetSummary } from "../datasets/useDatasets";
import { useJob } from "../imports/useImport";

/**
 * S-13 Export（UI 設計 12章 / 設計書 G-3）。
 *
 * **編集した内容を持ち出せる画面。** ここが無いと、この製品で直したデータを
 * 事業者が提出できない。
 *
 * 3 つを画面で明示する。
 *
 *   1. **出力する版**（第4.0版 / 第3版 / 取り込んだ構成のまま）。旧版だけの
 *      ファイルを落とすかどうかが変わる。既定を選ぶだけで済むが、選択の帰結を
 *      1 行で添える
 *   2. **ERROR があっても出力する。** 止めないことを先に言う（黙って出すと
 *      「検査に通った」と誤解される）
 *   3. **出したものの履歴。** 提出物と突き合わせられるように、ファイル名・
 *      SHA-256・ファイル数を残す
 */

type Depth = "gtfs_jp_4" | "gtfs_jp_3" | "as_imported" | "international";
type ComplianceStatus = "compliant" | "errors" | "unverified" | "not_applicable";

interface ExportRow {
  id: number;
  dataset_id: number;
  target_spec: string;
  status: string;
  filename: string;
  byte_size: number | null;
  sha256: string | null;
  file_counts: Record<string, number>;
  passthrough_files: string[];
  validation_run_id: number | null;
  error_count: number;
  compliance_status: ComplianceStatus;
  compliant: boolean;
  created_at: string;
}

const SPECS: Depth[] = ["gtfs_jp_4", "gtfs_jp_3", "international", "as_imported"];

const COMPLIANCE_BADGE: Record<ComplianceStatus, string> = {
  compliant: "badge badge-success",
  errors: "badge badge-error",
  unverified: "badge badge-warning",
  not_applicable: "badge badge-neutral",
};

const COMPLIANCE_BOX: Record<ComplianceStatus, string> = {
  compliant: "banner banner-success",
  errors: "banner banner-error",
  unverified: "banner banner-warning",
  not_applicable: "banner",
};

function complianceLabelKey(status: ComplianceStatus): MessageKey {
  return `export.compliance_${status}` as MessageKey;
}

/** 実行中とみなす Job の状態。 */
const RUNNING = new Set(["queued", "running"]);

function formatSize(bytes: number | null): string {
  if (bytes === null) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function ExportPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const { t, locale } = useI18n();
  const toast = useToast();
  const queryClient = useQueryClient();

  const summary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canExport = summary.data?.dataset.permissions.export ?? false;
  const reason = disabledReason("export", canExport, {
    busy: summary.data?.dataset.status === "importing",
  });

  // **Dataset の出力設定を初期値にする。** 概要の取得より先にこの画面を開くと
  // （キャッシュが無いとき）、`useState` の初期値だけでは設定が無視される
  const [targetSpec, setTargetSpec] = useInitialChoice<Depth>(
    summary.data?.dataset.export_target_spec,
    "gtfs_jp_4",
  );
  const [skipValidation, setSkipValidation] = useState(false);
  const [latest, setLatest] = useState<ExportRow | null>(null);

  const history = useQuery({
    queryKey: ["dataset", datasetId, "exports"],
    queryFn: () => api.get<ExportRow[]>(`/api/datasets/${datasetId}/exports`),
    enabled: Number.isFinite(datasetId),
  });

  // **出力は非同期である**（100 万行級では HTTP の待ち時間に収まらない /
  // 設計書 G-3）。POST は 202 で Job を返すだけなので、完了まで待って
  // `result.export_id` から成果物を引く
  const [jobId, setJobId] = useState<number | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const job = useJob(jobId);

  const run = useMutation({
    mutationFn: () =>
      api.post<{ id: number }>(`/api/datasets/${datasetId}/exports`, {
        target_spec: targetSpec,
        skip_validation: skipValidation,
      }),
    onSuccess: (created) => {
      setJobId(created.id);
      setLatest(null);
      setFailure(null);
    },
    onError: (error) => toast.showError(error),
  });

  const finishedJobId = useRef<number | null>(null);
  useEffect(() => {
    const current = job.data;
    if (!current || current.id === finishedJobId.current) return;

    if (current.status === "completed") {
      finishedJobId.current = current.id;
      const exportId = Number(current.result?.["export_id"]);
      const exportsKey = ["dataset", datasetId, "exports"] as const;
      // 事前検査で Validation の最新結果も変わる。履歴だけでなく概要・品質チェックも
      // 取り直さないと、出力後に古い指摘が残って画面と ZIP が食い違って見える。
      void (async () => {
        try {
          if (Number.isFinite(exportId)) {
            await queryClient.cancelQueries({ queryKey: exportsKey });
            const [row, list] = await Promise.all([
              api.get<ExportRow>(`/api/datasets/${datasetId}/exports/${exportId}`),
              api.get<ExportRow[]>(`/api/datasets/${datasetId}/exports`),
            ]);
            setLatest(row);
            // 一覧の再取得を待たず、新しい ZIP の行を履歴へ反映する
            queryClient.setQueryData<ExportRow[]>(exportsKey, list);
          } else {
            await queryClient.invalidateQueries({ queryKey: exportsKey });
          }
        } catch {
          void queryClient.invalidateQueries({ queryKey: exportsKey });
        }
        void queryClient.invalidateQueries({ queryKey: queryKeys.datasetSummary(datasetId) });
        void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "validation"] });
      })();
      toast.showSuccess(t("export.result"));
    } else if (current.status === "failed") {
      finishedJobId.current = current.id;
      setFailure(current.error_message ?? t("export.failed"));
    }
  }, [job.data, datasetId, queryClient, toast, t]);

  const busy = run.isPending || (job.data ? RUNNING.has(job.data.status) : jobId !== null);

  const remove = useMutation({
    mutationFn: (id: number) => api.delete<ExportRow>(`/api/datasets/${datasetId}/exports/${id}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "exports"] });
      setLatest(null);
    },
    onError: (error) => toast.showError(error),
  });

  const downloadUrl = (id: number) => `/api/datasets/${datasetId}/exports/${id}/download`;

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-xl font-bold">{t("export.title")}</h1>
        <p className="mt-0.5 text-sm text-[var(--ui-text-muted)]">{t("export.lead")}</p>
      </header>

      <section className="app-card space-y-3 p-4">
        <fieldset className="space-y-2">
          <legend className="mb-1 text-xs font-semibold text-[var(--ui-text-muted)]">
            {t("export.targetSpec")}
          </legend>
          {SPECS.map((spec) => (
            <label
              key={spec}
              className="select-card text-sm"
              data-selected={targetSpec === spec ? "true" : "false"}
            >
              <input
                type="radio"
                name="target-spec"
                checked={targetSpec === spec}
                onChange={() => setTargetSpec(spec)}
                className="mt-1"
              />
              <span>
                <span className="font-medium">{t(`export.spec_${spec}` as MessageKey)}</span>
                <span className="block text-xs text-[var(--ui-text-muted)]">
                  {t(`export.spec_${spec}_detail` as MessageKey)}
                </span>
              </span>
            </label>
          ))}
        </fieldset>

        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            checked={skipValidation}
            onChange={(event) => setSkipValidation(event.target.checked)}
            className="mt-1"
          />
          <span>
            {t("export.skipValidation")}
            <span className="block text-xs text-[var(--ui-text-muted)]">
              {t("export.skipValidationHint")}
            </span>
          </span>
        </label>

        <p className="banner">
          {t("export.scopeNotice")}
        </p>

        {/* **止めないことを先に言う。** 黙って出すと「検査に通った」と誤解される */}
        <p className="banner banner-info">
          {t("export.errorsNotice")}
        </p>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => run.mutate()}
            disabled={reason !== null || busy}
            title={reason ?? undefined}
            className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
          >
            {busy
              ? `${t("export.running")}${job.data?.step ? ` · ${job.data.step}` : ""}`
              : t("export.run")}
          </button>
          {reason && <span className="text-xs text-[var(--ui-text-muted)]">{reason}</span>}
        </div>

        {failure && (
          <p className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-3 py-2 text-xs text-[var(--state-error-text)]">
            {t("export.failed")}: {failure}
          </p>
        )}

        {run.isError && (
          <p className="text-xs text-[var(--state-error-text)]">
            {ApiError.is(run.error) ? describeError(run.error).message : t("errors.loadFailed")}
          </p>
        )}

        {latest && (
          <div className={`${COMPLIANCE_BOX[latest.compliance_status]} text-sm`}>
            <div className="flex flex-wrap items-center gap-2">
              <p className="font-medium">{t("export.result")}</p>
              <span className={COMPLIANCE_BADGE[latest.compliance_status]}>
                {t(complianceLabelKey(latest.compliance_status))}
              </span>
            </div>
            <p className="text-xs">
              {latest.filename} · {formatSize(latest.byte_size)} ·{" "}
              {t("export.files", { count: Object.keys(latest.file_counts).length })}
              {latest.error_count > 0 && (
                <> · {t("export.errorCount", { count: latest.error_count })}</>
              )}
            </p>
            <a
              href={downloadUrl(latest.id)}
              className="mt-1 inline-block rounded bg-[var(--ui-accent)] px-3 py-1 text-sm font-medium text-white hover:bg-[var(--ui-accent)]"
            >
              {t("export.download")}
            </a>
          </div>
        )}
      </section>

      <section className="app-card p-4">
        <h2 className="app-card-title mb-2">{t("export.history")}</h2>
        {history.isError && (
          <QueryError
            message={t("errors.loadFailed")}
            error={history.error}
            onRetry={() => void history.refetch()}
            compact
          />
        )}
        {history.isPending && (
          <div className="mt-1">
            <ListSkeleton rows={4} label="出力履歴を読み込み中…" />
          </div>
        )}
        {history.data?.length === 0 && (
          <p className="mt-1 text-sm text-[var(--ui-text-muted)]">{t("export.noHistory")}</p>
        )}
        <ul className="mt-1 divide-y divide-[var(--ui-border)]">
          {(history.data ?? []).map((item) => (
            <li key={item.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <span className="font-mono text-xs">{item.filename}</span>
              <span className="badge badge-neutral font-mono">{item.target_spec}</span>
              <span className={COMPLIANCE_BADGE[item.compliance_status]}>
                {t(complianceLabelKey(item.compliance_status))}
              </span>
              <span className="text-xs text-[var(--ui-text-muted)]">
                {new Date(item.created_at).toLocaleString(locale)}
              </span>
              <span className="text-xs text-[var(--ui-text-muted)]">
                {t("export.files", { count: Object.keys(item.file_counts).length })}
                {item.byte_size !== null && ` · ${formatSize(item.byte_size)}`}
              </span>
              {item.error_count > 0 && (
                <span className="text-xs text-[var(--state-error-text)]">
                  {t("export.errorCount", { count: item.error_count })}
                </span>
              )}
              <span
                className="ml-auto truncate font-mono text-[10px] text-[var(--ui-disabled-text)]"
                title={`${t("export.checksum")}: ${item.sha256 ?? ""}`}
              >
                {item.sha256?.slice(0, 12)}
              </span>
              {item.status === "ready" ? (
                <>
                  <a
                    href={downloadUrl(item.id)}
                    className="rounded border border-[var(--ui-border)] px-2 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
                  >
                    {t("export.download")}
                  </a>
                  {canExport && (
                    <button
                      type="button"
                      onClick={() => remove.mutate(item.id)}
                      className="rounded border border-[var(--ui-border)] px-2 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
                    >
                      {t("export.deleteFile")}
                    </button>
                  )}
                </>
              ) : (
                <span className="text-xs text-[var(--ui-text-muted)]">{t("export.deleted")}</span>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

export default ExportPage;
