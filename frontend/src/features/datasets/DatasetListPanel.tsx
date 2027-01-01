import { Link } from "react-router-dom";

import { QueryError } from "../../components/QueryError";
import { ListSkeleton } from "../../components/Skeleton";
import { DATASET_STATUS_BADGES, DATASET_STATUS_LABELS } from "./datasetStatus";
import { useDatasets } from "./useDatasets";

/**
 * ダッシュボードの Dataset 一覧（S-02 の下半分）。
 *
 * Project 一覧と分けているのは、**Dataset が作業の入口**であり、
 * Project を辿らずに直接開きたい場面が多いためである。
 */

export function DatasetListPanel() {
  const datasets = useDatasets({ pageSize: 20 });

  return (
    <section className="mt-10">
      <h2 className="text-base font-semibold">Dataset</h2>
      <p className="mt-0.5 text-sm text-slate-600 dark:text-slate-400">
        取り込んだ GTFS フィード。1 つの Dataset が 1 つのフィードに対応します。
      </p>

      {datasets.isPending && <ListSkeleton rows={3} label="Dataset 一覧を読み込み中…" />}

      {datasets.isError && (
        <div className="mt-3">
          <QueryError
            compact
            message="Dataset 一覧を取得できませんでした。"
            error={datasets.error}
            onRetry={() => void datasets.refetch()}
          />
        </div>
      )}

      {datasets.data && datasets.data.items.length === 0 && (
        <p className="mt-3 text-sm text-slate-500 dark:text-slate-400">
          まだありません。プロジェクトを開いて「+ 新規 Dataset」から作成し、 GTFS ZIP
          を取り込んでください。
        </p>
      )}

      {datasets.data && datasets.data.items.length > 0 && (
        <ul className="mt-4 divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white shadow-sm dark:bg-slate-900 dark:divide-slate-800 dark:border-slate-800">
          {datasets.data.items.map((dataset) => {
            const rows = Object.values(dataset.row_counts).reduce(
              (total, count) => total + count,
              0,
            );
            return (
              <li key={dataset.id} className="flex flex-wrap items-center gap-3 px-4 py-4">
                <Link
                  to={`/datasets/${dataset.id}`}
                  className="break-all font-medium text-sky-700 hover:underline dark:text-sky-400"
                >
                  {dataset.name}
                </Link>
                <span
                  className={`rounded px-1.5 py-0.5 text-xs ${
                    DATASET_STATUS_BADGES[dataset.status] ?? ""
                  }`}
                >
                  {DATASET_STATUS_LABELS[dataset.status] ?? dataset.status}
                </span>
                {dataset.gtfs_jp_version && (
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                    {dataset.gtfs_jp_version}
                  </span>
                )}
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  {dataset.project?.name ?? "—"}
                </span>
                <span className="ml-auto text-xs tabular-nums text-slate-500 dark:text-slate-400">
                  {rows > 0 ? `${rows.toLocaleString()} 行` : "—"}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
