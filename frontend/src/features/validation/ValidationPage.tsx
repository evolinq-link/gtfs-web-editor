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
import { Icon } from "../../components/Icon";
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
 * severity の色は 3 種で固定するが、**0 件には色を付けない**。件数がある
 * ときだけ左端のバーと数字に状態色を使い、0 件は灰色に落とす。
 */

const SEVERITY_STYLES: Record<string, string> = {
  ERROR: "state-error",
  WARNING: "state-warning",
  INFO: "state-info",
};

const SEVERITY_BAR: Record<string, string> = {
  ERROR: "border-l-[var(--state-error-text)]",
  WARNING: "border-l-[var(--state-warning-text)]",
  INFO: "border-l-[var(--state-info-text)]",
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
    <label className="flex items-center gap-1 text-xs text-[var(--ui-text-muted)]">
      <span className="font-semibold">チェックする規格</span>
      <select
        aria-label="チェックする規格"
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value as ValidationProfile)}
        title="この GTFS 規格に合わせて品質チェックを実行します"
        className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1.5 py-1 text-xs"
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
      <div className="app-card space-y-4 p-4">
        <BlockSkeleton lines={4} label="品質チェックを読み込み中…" />
      </div>
    );
  }

  if (latest.isError || !latest.data) {
    return (
      <div className="app-card space-y-4 p-4">
        <header className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-bold">{t("nav.validation")}</h1>
          <span className="ml-auto flex flex-wrap items-center gap-2">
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
              className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent-hover)]"
            >
              {checking ? "チェック中…" : "再チェックする"}
            </button>
          </span>
        </header>
        <p className="text-sm text-[var(--ui-text-muted)]">
          まだ実行されていません。取り込みを行うと自動で実行されます。
          <strong className="ml-1 text-[var(--ui-text)]">
            手で作ったデータでもここから実行できます。
          </strong>
        </p>
        <Link
          to={`/datasets/${datasetId}`}
          className="inline-block text-sm text-[var(--ui-accent)] hover:underline"
        >
          Dataset に戻る
        </Link>
      </div>
    );
  }

  const run = latest.data;
  const truncated = run.truncated_codes ?? [];
  const severityStyle = (value: string, count: number) =>
    count > 0 ? (SEVERITY_STYLES[value] ?? "") : "state-zero";

  return (
    <div className="app-card space-y-4 p-4">
      <header className="flex flex-wrap items-center gap-3 border-b border-[var(--ui-border)] pb-3">
        <div>
          <h1 className="text-xl font-bold">{t("nav.validation")}</h1>
          <p className="mt-0.5 text-xs text-[var(--ui-text-muted)]">
            {profileLabel(run.profile)} / {run.validator_version} / {run.trigger}
          </p>
        </div>
        <span className="ml-auto flex flex-wrap items-center gap-2">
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
            className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent-hover)]"
          >
            {checking ? "チェック中…" : "再チェックする"}
          </button>
        </span>
      </header>

      <div className="flex flex-wrap items-center gap-4 rounded-[var(--radius-card)] border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2">
        {(
          [
            ["ERROR", run.error_count],
            ["WARNING", run.warning_count],
            ["INFO", run.info_count],
          ] as const
        ).map(([label, count]) => (
          <div key={label} className="flex items-baseline gap-1.5">
            <span className="text-[11px] font-semibold text-[var(--ui-text-muted)]">{label}</span>
            <span className={`num text-xl font-bold ${severityStyle(label, count)}`}>
              {count.toLocaleString()}
            </span>
          </div>
        ))}
        {run.error_count === 0 && <span className="badge badge-success">問題なし</span>}
      </div>

      {truncated.length > 0 && (
        <p className="banner banner-warning">
          件数の多い指摘は保存を打ち切っています:{" "}
          {truncated
            .map((item) => `${item.code}（保存 ${item.stored} / 全 ${item.total}）`)
            .join("、")}
        </p>
      )}

      <div className="grid gap-4 md:grid-cols-[20rem_1fr]">
        {/* --- code ごとの集約 ------------------------------------------- */}
        <section className="min-w-0 space-y-1">
          <h2 className="text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
            コード別集計
          </h2>
          <button
            type="button"
            onClick={() => update({ code: null, page: "1" })}
            className={`flex w-full items-center justify-between rounded px-2 py-1.5 text-left text-sm ${
              code === undefined
                ? "bg-[var(--ui-accent-soft)] font-semibold text-[var(--ui-accent)]"
                : "hover:bg-[var(--ui-surface-subtle)]"
            }`}
          >
            <span>すべて</span>
            <span className="num text-xs text-[var(--ui-text-muted)]">
              {(run.error_count + run.warning_count + run.info_count).toLocaleString()}
            </span>
          </button>
          <div className="space-y-0.5">
            {run.by_code.map((item) => (
              <button
                key={item.code}
                type="button"
                onClick={() => update({ code: item.code, page: "1" })}
                className={`flex w-full items-center gap-2 rounded border-l-[3px] px-2 py-1 text-left text-sm ${
                  item.count > 0 ? (SEVERITY_BAR[item.severity] ?? "border-l-transparent") : "border-l-transparent"
                } ${
                  code === item.code
                    ? "bg-[var(--ui-accent-soft)] font-semibold text-[var(--ui-accent)]"
                    : "hover:bg-[var(--ui-surface-subtle)]"
                }`}
              >
                <span className={`min-w-0 flex-1 truncate font-mono text-xs ${SEVERITY_STYLES[item.severity] ?? ""}`} title={item.code}>
                  {item.code}
                </span>
                <span className={`num text-xs ${severityStyle(item.severity, item.count)}`}>
                  {item.count.toLocaleString()}
                </span>
              </button>
            ))}
          </div>
        </section>

        {/* --- 指摘の一覧 ------------------------------------------------ */}
        <section className="min-w-0 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="min-w-0 break-all text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
              {code ?? "すべての指摘"}
            </h2>
            <select
              value={severity ?? ""}
              onChange={(event) => update({ severity: event.target.value || null, page: "1" })}
              className="ml-auto rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1.5 py-0.5 text-xs"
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
              <ul className="divide-y divide-[var(--ui-border)] rounded-[var(--radius-card)] border border-[var(--ui-border)]">
                {issues.data.items.length === 0 && (
                  <li className="px-3 py-8 text-center text-sm text-[var(--ui-text-muted)]">
                    該当する指摘はありません。
                  </li>
                )}
                {issues.data.items.map((issue) => {
                  const fix = issueFixLink(datasetId, issue, specByTable);
                  const target = [
                    issue.filename
                      ? `${issue.filename}${issue.line_number !== null ? `:${issue.line_number}` : ""}`
                      : null,
                    issue.column_name,
                    issue.entity_gtfs_id ?? (issue.entity_pk !== null ? `#${issue.entity_pk}` : null),
                  ]
                    .filter(Boolean)
                    .join(" / ");
                  const body = (
                    <>
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`font-mono text-[11px] ${
                            SEVERITY_STYLES[issue.severity] ?? ""
                          }`}
                        >
                          {issue.code}
                        </span>
                        {target && (
                          <span className="font-mono text-[11px] text-[var(--ui-text-muted)]">
                            {target}
                          </span>
                        )}
                        {fix && (
                          <span className="ml-auto inline-flex items-center gap-0.5 whitespace-nowrap text-xs font-medium text-[var(--ui-accent)]">
                            開く
                            <Icon name="chevronRight" size={14} />
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-sm">{issue.message}</p>
                    </>
                  );
                  const rowClass = `block px-3 py-2.5 transition-colors ${
                    issue.severity === "ERROR"
                      ? "border-l-[3px] border-l-[var(--state-error-text)]"
                      : issue.severity === "WARNING"
                        ? "border-l-[3px] border-l-[var(--state-warning-text)]"
                        : "border-l-[3px] border-l-[var(--state-info-text)]"
                  } hover:bg-[var(--ui-surface-subtle)]`;
                  return (
                    <li key={issue.id}>
                      {fix ? (
                        <Link to={fix.path} className={`${rowClass} text-inherit no-underline`}>
                          {body}
                        </Link>
                      ) : (
                        <div className={rowClass}>{body}</div>
                      )}
                    </li>
                  );
                })}
              </ul>

              <div className="flex items-center gap-2 text-sm">
                <span className="text-[var(--ui-text-muted)]">
                  {issues.data.total !== null
                    ? `${issues.data.total.toLocaleString()} 件`
                    : `${issues.data.items.length} 件表示`}
                </span>
                <div className="ml-auto flex gap-1">
                  <button
                    type="button"
                    disabled={page <= 1}
                    onClick={() => update({ page: String(page - 1) })}
                    aria-label="前のページ"
                    className="rounded border border-[var(--ui-border)] px-1.5 py-0.5"
                  >
                    <Icon name="chevronLeft" size={14} />
                  </button>
                  <button
                    type="button"
                    disabled={!issues.data.has_more}
                    onClick={() => update({ page: String(page + 1) })}
                    aria-label="次のページ"
                    className="rounded border border-[var(--ui-border)] px-1.5 py-0.5"
                  >
                    <Icon name="chevronRight" size={14} />
                  </button>
                </div>
              </div>
            </>
          )}
        </section>
      </div>

      {runs.data && runs.data.items.length > 1 && (
        <details className="border-t border-[var(--ui-border)] pt-3">
          <summary className="cursor-pointer text-sm text-[var(--ui-accent)]">
            実行履歴（{runs.data.items.length} 件）
          </summary>
          <ul className="mt-2 space-y-1 text-xs text-[var(--ui-text-muted)]">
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
