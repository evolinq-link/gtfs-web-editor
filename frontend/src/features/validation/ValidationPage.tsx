import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api } from "../../api/client";
import type {
  Page,
  ValidationIssue,
  ValidationProfile,
  ValidationProfileOption,
  ValidationRun,
  ValidationRunDetail,
} from "../../api/types";
import { BlockSkeleton, ListSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { useI18n } from "../../i18n/context";
import { queryKeys } from "../../lib/queryKeys";
import { useDatasetSummary } from "../datasets/useDatasets";
import { useJob } from "../imports/useImport";
import { useTableSpecs } from "../tables/useTableData";
import { issueFixLink } from "./issueLink";
import { useRunValidation, useValidationProfiles } from "./useValidation";

/**
 * S-10 品質チェック（UI 設計 11章）。
 *
 * **既定は code ごとの集約で見せる。** 214 件を平坦に並べても作業にならない。
 * code を選ぶと該当する指摘の一覧に降りる。
 *
 * severity の色は 3 種で固定する（ERROR / WARNING / INFO）。指摘の意味は
 * code が持ち、色は「対応の緊急度」だけを伝える。
 */

const SEVERITY_STYLES: Record<string, string> = {
  ERROR: "text-rose-700 dark:text-rose-400",
  WARNING: "text-amber-700 dark:text-amber-400",
  INFO: "text-sky-700 dark:text-sky-400",
};

/** 標準のチェック規格。画面から別の版を選べる。 */
const DEFAULT_VALIDATION_PROFILE: ValidationProfile = "gtfs_jp_4";

/** プロファイル一覧を取得できないときの表示（選択自体は続けられる）。 */
const FALLBACK_PROFILES: ValidationProfileOption[] = [
  { name: "gtfs_jp_4", label: "GTFS-JP 第4.0版", file_count: 0 },
  { name: "gtfs_jp_3", label: "GTFS-JP 第3版", file_count: 0 },
  { name: "international", label: "GTFS 国際標準", file_count: 0 },
];

function ProfileSelector({
  value,
  onChange,
  options,
  disabled,
}: {
  value: ValidationProfile;
  onChange: (profile: ValidationProfile) => void;
  options: ValidationProfileOption[];
  disabled: boolean;
}) {
  return (
    <label className="flex items-center gap-1 text-xs text-slate-600 dark:text-slate-300">
      <span>チェックする規格</span>
      <select
        aria-label="チェックする規格"
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value as ValidationProfile)}
        title="この GTFS 規格に合わせて品質チェックを実行します"
        className="rounded border border-slate-300 bg-white px-1.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
      >
        {options.map((item) => (
          <option key={item.name} value={item.name}>
            {item.label}
          </option>
        ))}
      </select>
    </label>
  );
}

function useLatestRun(datasetId: number) {
  return useQuery({
    queryKey: queryKeys.validationLatest(datasetId),
    queryFn: () => api.get<ValidationRunDetail>(`/api/datasets/${datasetId}/validation/latest`),
    // 404（未実行）はエラー扱いにせず「まだ無い」として描く
    retry: false,
  });
}

function useRuns(datasetId: number) {
  return useQuery({
    queryKey: queryKeys.validationRuns(datasetId),
    queryFn: () =>
      api.get<Page<ValidationRun>>(`/api/datasets/${datasetId}/validation/runs`, {
        query: { page_size: 10 },
      }),
  });
}

function useIssues(
  datasetId: number,
  runId: number | undefined,
  params: { code?: string | undefined; severity?: string | undefined; page: number },
) {
  return useQuery({
    queryKey: queryKeys.validationIssues(datasetId, runId ?? 0, params),
    queryFn: () =>
      api.get<Page<ValidationIssue>>(
        `/api/datasets/${datasetId}/validation/runs/${runId ?? 0}/issues`,
        {
          query: {
            code: params.code,
            severity: params.severity,
            page: params.page,
            page_size: 50,
          },
        },
      ),
    enabled: Boolean(runId),
  });
}

export function ValidationPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const [searchParams, setSearchParams] = useSearchParams();

  const code = searchParams.get("code") ?? undefined;
  const severity = searchParams.get("severity") ?? undefined;
  const page = Number(searchParams.get("page") ?? "1");

  const latest = useLatestRun(datasetId);
  const runs = useRuns(datasetId);
  const issues = useIssues(datasetId, latest.data?.id, { code, severity, page });

  // 指摘の行き先と表示名は spec が持つ（`stops` ではなく「停留所」と出す）
  const specs = useTableSpecs(latest.data?.profile ?? undefined);
  // 読み込み前は `null`。「表が無い」と区別する（issueFixLink の判断に使う）
  const specByTable = specs.data
    ? new Map(specs.data.tables.map((item) => [item.table, item]))
    : null;

  const { t } = useI18n();
  const toast = useToast();
  const queryClient = useQueryClient();
  const summary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canEdit = summary.data?.dataset.permissions.edit_gtfs ?? false;

  // --- 再チェック ----------------------------------------------------------
  // **Job である。** 押した直後の応答は 202 で、結果はまだ無い。Job を追い、
  // 終わってから読み直す（「押したのに件数が変わらない」を作らない）
  const revalidate = useRunValidation(datasetId);
  const profiles = useValidationProfiles();
  const profileOptions = profiles.data?.profiles ?? FALLBACK_PROFILES;
  const [profile, setProfile] = useState<ValidationProfile>(DEFAULT_VALIDATION_PROFILE);
  const profileLabel = (value: string) =>
    profileOptions.find((item) => item.name === value)?.label ?? value;
  const [jobId, setJobId] = useState<number | null>(null);
  const job = useJob(jobId);
  const finishedJobId = useRef<number | null>(null);

  useEffect(() => {
    const current = job.data;
    if (!current || current.id === finishedJobId.current) return;
    if (current.status !== "completed" && current.status !== "failed") return;

    finishedJobId.current = current.id;
    setJobId(null);
    if (current.status === "completed") {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      toast.showSuccess("品質チェックが終わりました");
    } else {
      // **失敗を黙って飲まない。** 件数が古いままであることが分かるようにする
      toast.showError(new Error(current.error_message ?? "品質チェックに失敗しました。"));
    }
  }, [job.data, datasetId, queryClient, toast]);

  const checking = revalidate.isPending || jobId !== null;

  const runCheck = () => {
    revalidate.mutate(profile, {
      onSuccess: (result) => {
        setJobId(result.job_id ?? null);
        toast.showSuccess(
          "品質チェックを開始しました",
          `${profileLabel(profile)} の基準で検査します`,
        );
      },
      onError: (error) => toast.showError(error),
    });
  };

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    // 絞り込み・ページ送りは確定操作なので履歴へ残す
    setSearchParams(next);
  };

  if (latest.isPending) {
    return (
      <div className="space-y-4">
        <BlockSkeleton lines={4} label="品質チェックを読み込み中…" />
      </div>
    );
  }

  if (latest.isError || !latest.data) {
    return (
      <div className="space-y-3">
        <h1 className="text-lg font-semibold">{t("nav.validation")}</h1>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          まだ実行されていません。取り込みを行うと自動で実行されます。
          <strong className="ml-1">手で作ったデータでもここから実行できます。</strong>
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <ProfileSelector
            value={profile}
            onChange={setProfile}
            options={profileOptions}
            disabled={!canEdit || checking}
          />
          <button
            type="button"
            onClick={runCheck}
            disabled={!canEdit || checking}
            title={
              canEdit
                ? "データを直したあとに押すと、指摘を作り直します"
                : "この操作には編集権限が必要です"
            }
            className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            {checking ? "チェック中…" : "再チェックする"}
          </button>
        </div>
        <Link
          to={`/datasets/${datasetId}`}
          className="text-sm text-sky-700 hover:underline dark:text-sky-400"
        >
          Dataset に戻る
        </Link>
      </div>
    );
  }

  const run = latest.data;
  const truncated = run.truncated_codes ?? [];

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-baseline gap-3">
        <h1 className="text-lg font-semibold">{t("nav.validation")}</h1>
        <span className="text-sm text-slate-500 dark:text-slate-400">
          {profileLabel(run.profile)} / {run.validator_version} / {run.trigger}
        </span>
        <span className="ml-auto text-sm">
          <span className={SEVERITY_STYLES.ERROR}>ERROR {run.error_count}</span>
          <span className="mx-2 text-slate-300">|</span>
          <span className={SEVERITY_STYLES.WARNING}>WARNING {run.warning_count}</span>
          <span className="mx-2 text-slate-300">|</span>
          <span className={SEVERITY_STYLES.INFO}>INFO {run.info_count}</span>
        </span>
        <span className="flex flex-wrap items-center gap-2">
          <ProfileSelector
            value={profile}
            onChange={setProfile}
            options={profileOptions}
            disabled={!canEdit || checking}
          />
          <button
            type="button"
            onClick={runCheck}
            disabled={!canEdit || checking}
            title={
              canEdit
                ? "データを直したあとに押すと、指摘を作り直します"
                : "この操作には編集権限が必要です"
            }
            className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            {checking ? "チェック中…" : "再チェックする"}
          </button>
        </span>
      </header>

      {truncated.length > 0 && (
        <p className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200">
          件数の多い指摘は保存を打ち切っています:{" "}
          {truncated
            .map((item) => `${item.code}（保存 ${item.stored} / 全 ${item.total}）`)
            .join("、")}
        </p>
      )}

      <div className="grid gap-4 md:grid-cols-[20rem_1fr]">
        {/* --- code ごとの集約 ------------------------------------------- */}
        <section className="min-w-0 space-y-1">
          <h2 className="text-xs font-semibold tracking-wide text-slate-500 dark:text-slate-400">
            指摘の種類
          </h2>
          <button
            type="button"
            onClick={() => update({ code: null, page: "1" })}
            className={`block w-full rounded px-2 py-1 text-left text-sm ${
              code === undefined
                ? "bg-slate-100 font-medium dark:bg-slate-800"
                : "hover:bg-slate-50 dark:hover:bg-slate-900"
            }`}
          >
            すべて
          </button>
          {run.by_code.map((item) => (
            <button
              key={item.code}
              type="button"
              onClick={() => update({ code: item.code, page: "1" })}
              className={`flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm ${
                code === item.code
                  ? "bg-slate-100 font-medium dark:bg-slate-800"
                  : "hover:bg-slate-50 dark:hover:bg-slate-900"
              }`}
            >
              <span className={SEVERITY_STYLES[item.severity] ?? ""}>●</span>
              <span className="min-w-0 truncate" title={item.code}>
                {item.code}
              </span>
              <span className="ml-auto tabular-nums text-slate-500 dark:text-slate-400">
                {item.count.toLocaleString()}
              </span>
            </button>
          ))}
        </section>

        {/* --- 指摘の一覧 ------------------------------------------------ */}
        <section className="min-w-0 space-y-2">
          <div className="flex items-center gap-2">
            <h2 className="min-w-0 break-all text-xs font-semibold tracking-wide text-slate-500 dark:text-slate-400">
              {code ?? "すべての指摘"}
            </h2>
            <select
              value={severity ?? ""}
              onChange={(event) => update({ severity: event.target.value || null, page: "1" })}
              className="ml-auto rounded border border-slate-300 bg-white px-1 py-0.5 text-xs dark:border-slate-700 dark:bg-slate-900"
            >
              <option value="">すべての重大度</option>
              <option value="ERROR">ERROR のみ</option>
              <option value="WARNING">WARNING のみ</option>
              <option value="INFO">INFO のみ</option>
            </select>
          </div>

          {issues.isPending && (
            <ListSkeleton rows={6} label="指摘の一覧を読み込み中…" />
          )}

          {issues.data && (
            <>
              <ul className="divide-y divide-slate-100 rounded border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
                {issues.data.items.length === 0 && (
                  <li className="px-3 py-6 text-center text-sm text-slate-500">
                    該当する指摘はありません。
                  </li>
                )}
                {issues.data.items.map((issue) => {
                  const fix = issueFixLink(datasetId, issue, specByTable);
                  return (
                    <li key={issue.id} className="px-3 py-2 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={SEVERITY_STYLES[issue.severity] ?? ""}>
                          {issue.severity}
                        </span>
                        <span className="break-all text-xs text-slate-500 dark:text-slate-400">
                          {issue.code}
                        </span>
                        {issue.filename && (
                          <span className="text-xs text-slate-500 dark:text-slate-400">
                            {issue.filename}
                            {issue.line_number !== null ? `:${issue.line_number}` : ""}
                          </span>
                        )}
                        {/* **直す画面へ直接送る**（要件42）。行が分かる指摘は
                          その 1 行に絞って開く。表の先頭を開いても、どの行かを
                          利用者が探し直すことになる */}
                        {fix && (
                          <Link
                            to={fix.path}
                            className="ml-auto whitespace-nowrap text-xs text-sky-700 hover:underline dark:text-sky-400"
                          >
                            {fix.label} →
                          </Link>
                        )}
                      </div>
                      <p className="mt-0.5">{issue.message}</p>
                    </li>
                  );
                })}
              </ul>

              <div className="flex items-center gap-2 text-sm">
                <span className="text-slate-600 dark:text-slate-400">
                  {issues.data.total !== null
                    ? `${issues.data.total.toLocaleString()} 件`
                    : `${issues.data.items.length} 件表示`}
                </span>
                <div className="ml-auto flex gap-1">
                  <button
                    type="button"
                    disabled={page <= 1}
                    onClick={() => update({ page: String(page - 1) })}
                    className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40 dark:border-slate-700"
                  >
                    ‹
                  </button>
                  <button
                    type="button"
                    disabled={!issues.data.has_more}
                    onClick={() => update({ page: String(page + 1) })}
                    className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40 dark:border-slate-700"
                  >
                    ›
                  </button>
                </div>
              </div>
            </>
          )}
        </section>
      </div>

      {runs.data && runs.data.items.length > 1 && (
        <details>
          <summary className="cursor-pointer text-sm text-sky-700 dark:text-sky-400">
            実行履歴（{runs.data.items.length} 件）
          </summary>
          <ul className="mt-2 space-y-1 text-xs text-slate-600 dark:text-slate-400">
            {runs.data.items.map((item) => (
              <li key={item.id}>
                #{item.id} {new Date(item.started_at).toLocaleString("ja-JP")} /{" "}
                {profileLabel(item.profile)} / ERROR {item.error_count} / WARNING{" "}
                {item.warning_count}
                {item.id === run.id && <span className="ml-1">（最新）</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
