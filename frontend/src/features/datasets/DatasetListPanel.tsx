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
      <p className="mt-0.5 text-sm text-[var(--ui-text-muted)]">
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
        <p className="mt-3 text-sm text-[var(--ui-text-muted)]">
          まだありません。プロジェクトを開いて「+ 新規 Dataset」から作成し、 GTFS ZIP
          を取り込んでください。
        </p>
      )}

      {datasets.data && datasets.data.items.length > 0 && (
        <ul className="mt-4 divide-y divide-[var(--ui-border)] rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm bg-[var(--ui-surface)]">
          {datasets.data.items.map((dataset) => {
            const rows = Object.values(dataset.row_counts).reduce(
              (total, count) => total + count,
              0,
            );
            return (
              <li key={dataset.id} className="flex flex-wrap items-center gap-3 px-4 py-4">
                <Link
                  to={`/datasets/${dataset.id}`}
                  className="break-all font-medium text-[var(--ui-accent)] hover:underline"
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
                  <span className="rounded bg-[var(--state-neutral-bg)] px-1.5 py-0.5 text-xs text-[var(--ui-text-muted)] bg-[var(--ui-surface-subtle)] dark:text-[var(--ui-disabled-text)]">
                    {dataset.gtfs_jp_version}
                  </span>
                )}
                <span className="text-xs text-[var(--ui-text-muted)]">
                  {dataset.project?.name ?? "—"}
                </span>
                <span className="ml-auto text-xs tabular-nums text-[var(--ui-text-muted)]">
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
