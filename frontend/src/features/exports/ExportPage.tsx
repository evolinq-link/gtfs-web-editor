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
  compliant:
    "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950 dark:text-emerald-200",
  errors:
    "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950 dark:text-rose-200",
  unverified:
    "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100",
  not_applicable:
    "border-slate-300 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300",
};

const COMPLIANCE_BOX: Record<ComplianceStatus, string> = {
  compliant:
    "border-emerald-300 bg-emerald-50 dark:border-emerald-800 dark:bg-emerald-950",
  errors: "border-rose-300 bg-rose-50 dark:border-rose-800 dark:bg-rose-950",
  unverified: "border-amber-300 bg-amber-50 dark:border-amber-800 dark:bg-amber-950",
  not_applicable: "border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-slate-900",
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
        <h1 className="text-lg font-semibold">{t("export.title")}</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">{t("export.lead")}</p>
      </header>

      <section className="space-y-3 rounded border border-slate-200 p-4 dark:border-slate-800">
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">{t("export.targetSpec")}</legend>
          {SPECS.map((spec) => (
            <label
              key={spec}
              className="flex cursor-pointer items-start gap-2 rounded px-2 py-1.5 text-sm hover:bg-slate-50 dark:hover:bg-slate-900"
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
                <span className="block text-xs text-slate-500 dark:text-slate-400">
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
            <span className="block text-xs text-slate-500 dark:text-slate-400">
              {t("export.skipValidationHint")}
            </span>
          </span>
        </label>

        <p className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
          {t("export.scopeNotice")}
        </p>

        {/* **止めないことを先に言う。** 黙って出すと「検査に通った」と誤解される */}
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
          {t("export.errorsNotice")}
        </p>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => run.mutate()}
            disabled={reason !== null || busy}
            title={reason ?? undefined}
            className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            {busy
              ? `${t("export.running")}${job.data?.step ? ` · ${job.data.step}` : ""}`
              : t("export.run")}
          </button>
          {reason && <span className="text-xs text-slate-500 dark:text-slate-400">{reason}</span>}
        </div>

        {failure && (
          <p className="rounded border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-900 dark:border-rose-800 dark:bg-rose-950 dark:text-rose-100">
            {t("export.failed")}: {failure}
          </p>
        )}

        {run.isError && (
          <p className="text-xs text-rose-700 dark:text-rose-400">
            {ApiError.is(run.error) ? describeError(run.error).message : t("errors.loadFailed")}
          </p>
        )}

        {latest && (
          <div
            className={`rounded border px-3 py-2 text-sm ${COMPLIANCE_BOX[latest.compliance_status]}`}
          >
            <div className="flex flex-wrap items-center gap-2">
              <p className="font-medium">{t("export.result")}</p>
              <span
                className={`rounded border px-1.5 text-xs ${COMPLIANCE_BADGE[latest.compliance_status]}`}
              >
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
              className="mt-1 inline-block rounded bg-sky-600 px-3 py-1 text-sm font-medium text-white hover:bg-sky-700"
            >
              {t("export.download")}
            </a>
          </div>
        )}
      </section>

      <section>
        <h2 className="text-sm font-semibold">{t("export.history")}</h2>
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
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{t("export.noHistory")}</p>
        )}
        <ul className="mt-1 divide-y divide-slate-200 dark:divide-slate-800">
          {(history.data ?? []).map((item) => (
            <li key={item.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <span className="font-mono text-xs">{item.filename}</span>
              <span className="rounded bg-slate-100 px-1.5 text-xs dark:bg-slate-800">
                {item.target_spec}
              </span>
              <span
                className={`rounded border px-1.5 text-[11px] ${COMPLIANCE_BADGE[item.compliance_status]}`}
              >
                {t(complianceLabelKey(item.compliance_status))}
              </span>
              <span className="text-xs text-slate-500">
                {new Date(item.created_at).toLocaleString(locale)}
              </span>
              <span className="text-xs text-slate-500">
                {t("export.files", { count: Object.keys(item.file_counts).length })}
                {item.byte_size !== null && ` · ${formatSize(item.byte_size)}`}
              </span>
              {item.error_count > 0 && (
                <span className="text-xs text-rose-700 dark:text-rose-400">
                  {t("export.errorCount", { count: item.error_count })}
                </span>
              )}
              <span
                className="ml-auto truncate font-mono text-[10px] text-slate-400"
                title={`${t("export.checksum")}: ${item.sha256 ?? ""}`}
              >
                {item.sha256?.slice(0, 12)}
              </span>
              {item.status === "ready" ? (
                <>
                  <a
                    href={downloadUrl(item.id)}
                    className="rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    {t("export.download")}
                  </a>
                  {canExport && (
                    <button
                      type="button"
                      onClick={() => remove.mutate(item.id)}
                      className="rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      {t("export.deleteFile")}
                    </button>
                  )}
                </>
              ) : (
                <span className="text-xs text-slate-500">{t("export.deleted")}</span>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

export default ExportPage;
