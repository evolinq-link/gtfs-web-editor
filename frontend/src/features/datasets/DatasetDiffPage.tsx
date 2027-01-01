import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { QueryError } from "../../components/QueryError";
import { BlockSkeleton, ListSkeleton } from "../../components/Skeleton";
import { useI18n } from "../../i18n/context";
import type { MessageKey } from "../../i18n/context";
import { REVISION_ROLE_LABELS } from "./datasetStatus";
import { useDatasetSummary, useDatasets } from "./useDatasets";
import { useDatasetComparison, useTripStopTimesDiff } from "./useDatasetDiff";
import type { RowDiff, TableDiff } from "./useDatasetDiff";

/**
 * 改正差分（コミュニティバス向け機能）。
 *
 * **2 つの Dataset を自然キーで突き合わせて見せる。** この製品では改正の
 * たびに Dataset を複製して作り直す運用（`CopyDatasetDialog`）を既に持って
 * いるため、「改正前」「改正後」はどちらも 1 つの Dataset として存在する。
 * それを比べたいという要望に応える画面。
 */

function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return `${value.length} 件`;
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return String(value);
  }
  return JSON.stringify(value);
}

function RowList({
  rows,
  emptyKey,
}: {
  rows: RowDiff[];
  emptyKey: MessageKey;
}) {
  const { t } = useI18n();
  if (rows.length === 0) {
    return (
      <p className="text-xs text-slate-500 dark:text-slate-400">
        {t(emptyKey)}
      </p>
    );
  }
  return (
    <ul className="space-y-0.5 text-sm">
      {rows.map((row) => (
        <li key={row.key}>
          <span className="font-mono">{row.key}</span>
          {row.label && (
            <span className="ml-1 text-slate-500 dark:text-slate-400">
              {row.label}
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function TripDetailPanel({
  datasetId,
  otherDatasetId,
  tripId,
  onClose,
}: {
  datasetId: number;
  otherDatasetId: number;
  tripId: string;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const detail = useTripStopTimesDiff(datasetId, otherDatasetId, tripId);

  return (
    <div className="mt-2 rounded border border-slate-300 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-900">
      <div className="flex items-center justify-between">
        <h4 className="text-sm font-semibold">
          {t("datasetDiff.tripDetailTitle", { tripId })}
        </h4>
        <button
          type="button"
          onClick={onClose}
          className="rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          {t("datasetDiff.close")}
        </button>
      </div>

      {detail.isPending && (
        <div className="mt-2">
          <ListSkeleton rows={3} label="停車時刻の差分を読み込み中…" />
        </div>
      )}

      {detail.isError && (
        <QueryError
          message={t("datasetDiff.loadFailed")}
          error={detail.error}
          onRetry={() => void detail.refetch()}
          compact
        />
      )}

      {detail.data && (
        <div className="mt-2 grid gap-4 sm:grid-cols-2">
          {[detail.data.base, detail.data.target].map((rows, sideIndex) => (
            <table key={sideIndex} className="w-full border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-300 text-left dark:border-slate-700">
                  <th className="py-1 pr-2">{t("datasetDiff.stopSequence")}</th>
                  <th className="py-1 pr-2">{t("datasetDiff.stopName")}</th>
                  <th className="py-1 pr-2">{t("datasetDiff.arrival")}</th>
                  <th className="py-1">{t("datasetDiff.departure")}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr
                    key={row.stop_sequence}
                    className="border-b border-slate-100 dark:border-slate-800"
                  >
                    <td className="py-0.5 pr-2 tabular-nums">
                      {row.stop_sequence}
                    </td>
                    <td className="py-0.5 pr-2">
                      {row.stop_name ?? row.stop_id ?? "—"}
                    </td>
                    <td className="py-0.5 pr-2 font-mono tabular-nums">
                      {row.arrival_time}
                    </td>
                    <td className="py-0.5 font-mono tabular-nums">
                      {row.departure_time}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ))}
        </div>
      )}
    </div>
  );
}

function ChangedRow({
  row,
  datasetId,
  otherDatasetId,
  isTrip,
}: {
  row: RowDiff;
  datasetId: number;
  otherDatasetId: number;
  isTrip: boolean;
}) {
  const { t } = useI18n();
  const [showDetail, setShowDetail] = useState(false);
  const stopTimesChanged = row.changes.some((c) => c.field === "stop_times");
  const otherChanges = row.changes.filter((c) => c.field !== "stop_times");

  return (
    <li className="rounded border border-slate-200 px-2 py-1.5 dark:border-slate-800">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-mono">{row.key}</span>
        {row.label && (
          <span className="text-slate-500 dark:text-slate-400">
            {row.label}
          </span>
        )}
      </div>
      {otherChanges.length > 0 && (
        <ul className="mt-1 space-y-0.5 text-xs text-slate-600 dark:text-slate-400">
          {otherChanges.map((change) => (
            <li key={change.field}>
              {t("datasetDiff.fieldChange", {
                field: change.field,
                before: formatValue(change.before),
                after: formatValue(change.after),
              })}
            </li>
          ))}
        </ul>
      )}
      {isTrip && stopTimesChanged && (
        <div className="mt-1">
          <p className="text-xs text-amber-700 dark:text-amber-400">
            {t("datasetDiff.stopTimesChanged")}{" "}
            <button
              type="button"
              onClick={() => setShowDetail((current) => !current)}
              className="underline"
            >
              {t("datasetDiff.viewTripDetail")}
            </button>
          </p>
          {showDetail && (
            <TripDetailPanel
              datasetId={datasetId}
              otherDatasetId={otherDatasetId}
              tripId={row.key}
              onClose={() => setShowDetail(false)}
            />
          )}
        </div>
      )}
    </li>
  );
}

function TableDiffSection({
  diff,
  datasetId,
  otherDatasetId,
}: {
  diff: TableDiff;
  datasetId: number;
  otherDatasetId: number;
}) {
  const { t } = useI18n();
  const isTrip = diff.table === "trips";

  return (
    <section className="space-y-2 rounded border border-slate-200 p-3 dark:border-slate-800">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold">
          {t(`datasetDiff.table_${diff.table}` as MessageKey)}
        </h2>
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {t("datasetDiff.unchanged", { count: diff.unchanged_count })}
        </span>
      </div>

      {diff.truncated && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          {t("datasetDiff.truncatedNotice")}
        </p>
      )}

      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <h3 className="text-xs font-medium text-emerald-700 dark:text-emerald-400">
            {t("datasetDiff.added")} ({diff.added.length})
          </h3>
          <RowList rows={diff.added} emptyKey="datasetDiff.noAdded" />
        </div>
        <div>
          <h3 className="text-xs font-medium text-rose-700 dark:text-rose-400">
            {t("datasetDiff.removed")} ({diff.removed.length})
          </h3>
          <RowList rows={diff.removed} emptyKey="datasetDiff.noRemoved" />
        </div>
        <div>
          <h3 className="text-xs font-medium text-amber-700 dark:text-amber-400">
            {t("datasetDiff.changed")} ({diff.changed.length})
          </h3>
          {diff.changed.length === 0 ? (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              {t("datasetDiff.noChanged")}
            </p>
          ) : (
            <ul className="space-y-1">
              {diff.changed.map((row) => (
                <ChangedRow
                  key={row.key}
                  row={row}
                  datasetId={datasetId}
                  otherDatasetId={otherDatasetId}
                  isTrip={isTrip}
                />
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}

export function DatasetDiffPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const { t } = useI18n();

  const summary = useDatasetSummary(datasetId);
  const projectId = summary.data?.dataset.project?.id;
  const siblings = useDatasets({ projectId, pageSize: 100 });

  const [targetId, setTargetId] = useState<number | null>(null);
  const comparison = useDatasetComparison(datasetId, targetId);

  const candidates = (siblings.data?.items ?? []).filter(
    (item) => item.id !== datasetId,
  );

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-lg font-semibold">
          {t("datasetDiff.title")}
          {summary.data?.dataset.revision_role && (
            <span className="ml-2 text-sm font-normal text-slate-500 dark:text-slate-400">
              ({REVISION_ROLE_LABELS[summary.data.dataset.revision_role]})
            </span>
          )}
        </h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          {t("datasetDiff.lead")}
        </p>
      </header>

      {siblings.isPending && (
        <BlockSkeleton lines={3} label="比較できる Dataset を読み込み中…" />
      )}

      {siblings.isSuccess && candidates.length === 0 ? (
        <div className="rounded border border-dashed border-slate-300 p-3 text-sm dark:border-slate-700">
          <p className="text-slate-600 dark:text-slate-400">
            {t("datasetDiff.noCandidates")}
          </p>
          <Link
            to={projectId === undefined ? "/new" : `/new?project=${projectId}`}
            className="mt-2 inline-block rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700"
          >
            {t("datasetDiff.noCandidatesAction")}
          </Link>
        </div>
      ) : (
        <label className="block text-sm">
          <span className="font-medium">{t("datasetDiff.pickTarget")}</span>
          <select
            value={targetId ?? ""}
            onChange={(event) =>
              setTargetId(event.target.value ? Number(event.target.value) : null)
            }
            className="mt-1 block w-72 rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">{t("datasetDiff.pickTargetPlaceholder")}</option>
            {candidates.map((item) => (
              <option key={item.id} value={item.id}>
                {item.revision_role
                  ? `${item.name}（${REVISION_ROLE_LABELS[item.revision_role]}）`
                  : item.name}
              </option>
            ))}
          </select>
        </label>
      )}

      {comparison.isPending && targetId !== null && (
        <ListSkeleton rows={4} label="改正差分を読み込み中…" />
      )}

      {comparison.isError && (
        <QueryError
          message={t("datasetDiff.loadFailed")}
          error={comparison.error}
          onRetry={() => void comparison.refetch()}
        />
      )}

      {comparison.data && targetId !== null && (
        <div className="space-y-3">
          {comparison.data.tables.map((diff) => (
            <TableDiffSection
              key={diff.table}
              diff={diff}
              datasetId={datasetId}
              otherDatasetId={targetId}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export default DatasetDiffPage;
