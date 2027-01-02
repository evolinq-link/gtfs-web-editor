import { Link, useParams } from "react-router-dom";

import type { Dataset, DatasetSummary, TableSpec } from "../../api/types";
import { InlineRename } from "../../components/InlineRename";
import { BlockSkeleton, ListSkeleton } from "../../components/Skeleton";
import { disabledReason } from "../../lib/permissionReason";
import { useTableSpecs } from "../tables/useTableData";
import { CalendarOverviewCard } from "./CalendarOverviewCard";
import { SpecSettingsCard } from "./SpecSettingsCard";
import { useDatasetFiles, useDatasetSummary, useUpdateDataset } from "./useDatasets";

/**
 * S-04 Dataset Detail（UI 設計 5章）。
 *
 * `GET /api/datasets/{ds}/summary` の 1 リクエストで主要部を描く。
 *
 * **「移行の残り作業」がこの画面の核である。** 版が混在する前提では
 * （設計書 A-5-6）、利用者の関心は「このデータを第4.0版として出せる状態に
 * するには何が足りないか」であり、Validation の生の一覧ではなく
 * 作業単位に集約して見せる。
 */

const STATUS_LABELS: Record<string, string> = {
  created: "作成済み（未取り込み）",
  importing: "取り込み中",
  ready: "利用可能",
  validation_error: "検証エラーあり",
  editing: "編集中",
  archived: "アーカイブ",
  import_failed: "取り込み失敗",
};

const VERSION_LABELS: Record<string, string> = {
  jp_1: "GTFS-JP 初版",
  jp_2: "GTFS-JP 第2版",
  jp_3: "GTFS-JP 第3版",
  jp_4: "GTFS-JP 第4.0版",
  international: "GTFS 国際標準",
  unknown: "判定できず",
};

/** 移行作業として集約する Validation コード（UI 設計 5章）。 */
const MIGRATION_GROUPS: { codes: string[]; label: string; to: string | null }[] = [
  {
    codes: ["JP_MISSING_STOP_NAME_READING"],
    label: "停留所名の読み仮名（ja-Hrkt）が未設定",
    to: "readings",
  },
  {
    codes: ["JP_MISSING_RECOMMENDED_READING"],
    label: "推奨フィールドの読み仮名が未設定",
    to: "readings",
  },
  {
    codes: ["JP_MISSING_ENGLISH_TRANSLATION"],
    label: "英語（en）の翻訳が未設定",
    to: "readings",
  },
  {
    codes: ["JP_DEPRECATED_EXTENSION_FILE"],
    label: "第4.0版では不要なファイルが含まれる",
    to: null,
  },
  { codes: ["MISSING_REQUIRED_FILE", "MISSING_REQUIRED_COLUMN"], label: "必須の欠落", to: null },
];

function formatBytes(size: number | null): string {
  if (size === null) return "—";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

function formatDate(value: string | null): string {
  if (!value) return "—";
  // API は YYYYMMDD（GTFS 表記）で返す
  if (/^\d{8}$/.test(value)) {
    return `${value.slice(0, 4)}-${value.slice(4, 6)}-${value.slice(6, 8)}`;
  }
  return new Date(value).toLocaleString("ja-JP");
}

/**
 * 取得元の表示（要件40 の精神）。
 *
 * リポジトリから取った場合は事業者とフィードまで出す。どの版を取り込んだのかが
 * 後から分からないと、更新時に同じフィードを選べない。
 */
function sourceLabel(dataset: Dataset): string {
  if (dataset.source_repository_id) {
    const [registry, feed] = dataset.source_repository_id.split(":");
    const label = registry === "gtfs_data_jp" ? "GTFS データリポジトリ" : (registry ?? "");
    return `${label}（${feed ?? ""}）`;
  }
  switch (dataset.source_type) {
    case "upload":
      return "ZIP のアップロード";
    case "url":
      return dataset.source_url ?? "URL";
    case "export_copy":
      return "Export の複製";
    default:
      return dataset.source_type;
  }
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="mb-2 text-xs font-semibold tracking-wide text-slate-500 dark:text-slate-400">
        {title}
      </h2>
      {children}
    </section>
  );
}

function ValidationCard({ summary, datasetId }: { summary: DatasetSummary; datasetId: number }) {
  const validation = summary.validation;

  return (
    <Card title="品質チェック">
      {validation.latest_run_id === null ? (
        <p className="text-sm text-slate-500 dark:text-slate-400">まだ実行していません。</p>
      ) : (
        <>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 text-sm">
            <dt className="text-rose-600 dark:text-rose-400">ERROR</dt>
            <dd className="text-right tabular-nums">{validation.error_count.toLocaleString()}</dd>
            <dt className="text-amber-600 dark:text-amber-400">WARNING</dt>
            <dd className="text-right tabular-nums">{validation.warning_count.toLocaleString()}</dd>
            <dt className="text-sky-700 dark:text-sky-400">INFO</dt>
            <dd className="text-right tabular-nums">{validation.info_count.toLocaleString()}</dd>
          </dl>
          <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
            {formatDate(validation.finished_at)} / {validation.profile}
          </p>
          {validation.truncated && (
            <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
              指摘は上限で打ち切られています（実際の件数はこれより多い）。
            </p>
          )}
        </>
      )}
      <Link
        to={`/datasets/${datasetId}/validation`}
        className="mt-2 inline-block text-sm text-sky-700 hover:underline dark:text-sky-400"
      >
        詳細を見る
      </Link>
    </Card>
  );
}

export function DatasetDetailPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);

  const summaryQuery = useDatasetSummary(datasetId);
  const filesQuery = useDatasetFiles(datasetId);
  const specsQuery = useTableSpecs(summaryQuery.data?.dataset.validation_profile ?? undefined);
  const updateDataset = useUpdateDataset();

  if (summaryQuery.isPending) {
    return (
      <div className="space-y-4" role="status" aria-live="polite">
        <span className="sr-only">Dataset を読み込み中…</span>
        <BlockSkeleton lines={4} label="Dataset を読み込み中…" />
        <ListSkeleton rows={4} label="Dataset の集計を読み込み中…" />
      </div>
    );
  }
  if (summaryQuery.isError || !summaryQuery.data) {
    return (
      <div className="space-y-2">
        <p role="alert" className="text-sm text-rose-700 dark:text-rose-400">
          Dataset を読み込めませんでした。
        </p>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <button
            type="button"
            onClick={() => void summaryQuery.refetch()}
            className="rounded border border-slate-300 px-2 py-1 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            再試行
          </button>
          <Link
            to="/dashboard"
            className="text-sky-700 hover:underline dark:text-sky-400"
          >
            ダッシュボードへ
          </Link>
        </div>
      </div>
    );
  }

  const summary = summaryQuery.data;
  const dataset = summary.dataset;
  const rowCounts = Object.entries(summary.row_counts).sort((a, b) => b[1] - a[1]);
  const specByTable = new Map<string, TableSpec>(
    (specsQuery.data?.tables ?? []).map((item) => [item.table, item]),
  );

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-baseline gap-3">
        <div>
          <h1 className="text-lg font-semibold">
            <InlineRename
              value={dataset.name}
              disabledReason={disabledReason("edit_gtfs", dataset.permissions.edit_gtfs, {
                readonly: dataset.is_readonly,
                busy: dataset.status === "importing",
              })}
              ariaLabel="Dataset の名前を変更する"
              onSave={(name) =>
                updateDataset.mutateAsync({ datasetId: dataset.id, version: dataset.version, name })
              }
            />
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {dataset.project ? (
              <Link to={`/projects/${dataset.project.id}`} className="hover:underline">
                {dataset.project.name}
              </Link>
            ) : (
              "（Project なし）"
            )}
            {" / "}Dataset #{dataset.id}
          </p>
        </div>
        <Link
          to={`/datasets/${dataset.id}/import`}
          className="ml-auto rounded border border-slate-300 px-2 py-1 text-sm hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          GTFS を取り込む
        </Link>
      </header>

      {/* **空の Dataset は次の操作が分からない。** 取り込みだけでなく、表編集から
          ゼロで作り始める道も同じ重みで見せる（取り込みが必須だと誤解させない） */}
      {dataset.status === "created" && (
        <div className="flex flex-wrap items-center gap-3 rounded border border-sky-300 bg-sky-50 px-3 py-2 text-sm dark:border-sky-800 dark:bg-sky-950">
          <span>
            この Dataset にはまだ GTFS が入っていません。GTFS ZIP を取り込むか、
            表編集から 1 行ずつ作り始められます。
          </span>
          <Link
            to={`/datasets/${dataset.id}/tables/agency`}
            className="ml-auto rounded border border-sky-600 px-3 py-1 text-xs font-medium text-sky-700 hover:bg-sky-100 dark:border-sky-500 dark:text-sky-300 dark:hover:bg-sky-900"
          >
            表編集で作り始める
          </Link>
          <Link
            to={`/datasets/${dataset.id}/import`}
            className="rounded bg-sky-600 px-3 py-1 text-xs font-medium text-white hover:bg-sky-700"
          >
            GTFS ZIP を取り込む
          </Link>
        </div>
      )}

      {dataset.status === "import_failed" && (
        <div className="flex flex-wrap items-center gap-3 rounded border border-rose-300 bg-rose-50 px-3 py-2 text-sm dark:border-rose-800 dark:bg-rose-950">
          <span>直前の取り込みが失敗しました。原因は処理の詳細で確認できます。</span>
          <Link
            to={`/datasets/${dataset.id}/import`}
            className="ml-auto rounded border border-rose-400 px-2 py-1 text-xs hover:bg-rose-100 dark:border-rose-700 dark:hover:bg-rose-900"
          >
            取り込みをやり直す
          </Link>
        </div>
      )}

      {summary.running_jobs.length > 0 && (
        <div className="rounded border border-sky-200 bg-sky-50 px-3 py-2 text-sm dark:border-sky-900 dark:bg-sky-950">
          {summary.running_jobs.map((job) => (
            <p key={job.id}>
              {job.type} を実行中: {job.step ?? "待機中"}（{job.progress}%）
              <Link to="/jobs" className="ml-2 text-sky-700 hover:underline dark:text-sky-300">
                処理を見る
              </Link>
            </p>
          ))}
        </div>
      )}

      <div className="grid gap-3 md:grid-cols-3">
        <Card title="状態">
          <p className="text-sm font-medium">{STATUS_LABELS[dataset.status] ?? dataset.status}</p>
          <dl className="mt-2 space-y-1 text-xs text-slate-600 dark:text-slate-400">
            <div>
              有効期間: {formatDate(dataset.feed_start_date)} 〜 {formatDate(dataset.feed_end_date)}
            </div>
            <div>取込: {formatDate(dataset.imported_at)}</div>
            {/* **どこから取ったかを残す。** リポジトリの版を追跡できるようにする */}
            <div>取得元: {sourceLabel(dataset)}</div>
            <div>
              原本: {dataset.original_filename ?? "—"}（{formatBytes(dataset.original_file_size)}）
              {/* 原本が無いと Tier D を Export できない（設計書 D-15） */}
              {dataset.original_filename &&
                (summary.original_available ? (
                  <span className="ml-1 text-emerald-700 dark:text-emerald-400">✓ 保持中</span>
                ) : (
                  <span className="ml-1 text-rose-600 dark:text-rose-400">✖ 見つかりません</span>
                ))}
            </div>
          </dl>
        </Card>

        <ValidationCard summary={summary} datasetId={datasetId} />

        <SpecSettingsCard dataset={dataset} />
      </div>

      {/* --- 移行の残り作業 ---------------------------------------------- */}
      <MigrationPanel summary={summary} datasetId={datasetId} />

      {/* --- 運行日カレンダー ---------------------------------------------- */}
      {/* **「この日はどの路線が走るのか」を暦で確かめられるようにする。**
          曜日設定（calendar）と例外日（calendar_dates）を別々に見ても、実際に
          動く日は頭の中で合成することになる。今月から 1 か月ぶんを描く */}
      <CalendarOverviewCard
        datasetId={datasetId}
        readonly={dataset.is_readonly}
        canEdit={dataset.permissions.edit_gtfs}
      />

      {/* --- データ ------------------------------------------------------- */}
      <Card title="データ">
        {rowCounts.length === 0 ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">まだ取り込まれていません。</p>
        ) : (
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
            {rowCounts.map(([table, count]) => {
              const spec = specByTable.get(table);
              return (
                <li key={table}>
                  <Link
                    to={`/datasets/${datasetId}/tables/${table}`}
                    className="hover:underline"
                    title={spec?.label ?? table}
                  >
                    {table}{" "}
                    <span className="tabular-nums text-slate-600 dark:text-slate-400">
                      {count.toLocaleString()}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}

        {filesQuery.data && filesQuery.data.length > 0 && (
          <details className="mt-3">
            <summary className="cursor-pointer text-sm text-sky-700 dark:text-sky-400">
              ファイル構成を見る（{filesQuery.data.length} ファイル）
            </summary>
            <table className="mt-2 w-full text-xs">
              <thead className="text-left text-slate-500 dark:text-slate-400">
                <tr>
                  <th className="py-1">ファイル</th>
                  <th>行数</th>
                  <th>文字コード</th>
                  <th>改行</th>
                  <th>未知列</th>
                </tr>
              </thead>
              <tbody>
                {filesQuery.data.map((file) => (
                  <tr
                    key={file.filename}
                    className="border-t border-slate-100 dark:border-slate-800"
                  >
                    <td className="py-1">
                      {file.filename}
                      {!file.recognized && (
                        <span
                          className="ml-1 rounded bg-slate-100 px-1 text-[10px] dark:bg-slate-800"
                          title="仕様に無いファイル。原本 ZIP から Export へ素通しします"
                        >
                          素通し
                        </span>
                      )}
                    </td>
                    <td className="tabular-nums">{file.row_count?.toLocaleString() ?? "—"}</td>
                    <td>
                      {file.encoding}
                      {file.encoding === "cp932" && (
                        <span className="ml-1 text-amber-700 dark:text-amber-400">⚠</span>
                      )}
                    </td>
                    <td>{file.newline}</td>
                    <td>{file.unknown_columns.join(", ") || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        )}
      </Card>
    </div>
  );
}

/**
 * 「移行の残り作業」パネル。
 *
 * Validation の `by_code` を作業単位のグループへ畳んで見せる。214 件を
 * 平坦に並べても作業にならない（UI 設計 11章と同じ理由）。
 */
function MigrationPanel({ summary, datasetId }: { summary: DatasetSummary; datasetId: number }) {
  const target = summary.dataset.export_target_spec;
  const source = summary.dataset.gtfs_jp_version;

  if (summary.validation.latest_run_id === null) {
    return null;
  }

  return (
    <Card title="移行の残り作業">
      <p className="mb-2 text-sm">
        この Dataset は
        <strong className="mx-1">
          {source ? (VERSION_LABELS[source] ?? source) : "版が未判定"}
        </strong>
        として取り込まれ、
        <strong className="mx-1">{target ?? "取り込み元と同じ形式"}</strong>
        で出力する設定です。
      </p>
      <p className="text-xs text-slate-500 dark:text-slate-400">
        残り作業の内訳は Validation 画面で code ごとに確認できます。
      </p>
      <ul className="mt-2 space-y-1 text-sm">
        {MIGRATION_GROUPS.map((group) => (
          <li key={group.label} className="flex items-center gap-2">
            <span className="text-slate-400">•</span>
            <span>{group.label}</span>
            <Link
              to={
                group.to === "readings"
                  ? `/datasets/${datasetId}/readings`
                  : `/datasets/${datasetId}/validation?code=${group.codes[0] ?? ""}`
              }
              className="ml-auto text-xs text-sky-700 hover:underline dark:text-sky-400"
            >
              {group.to === "readings" ? "読み仮名画面へ" : "該当を見る"}
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );
}
