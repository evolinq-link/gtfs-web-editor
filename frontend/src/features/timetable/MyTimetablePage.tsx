import { useState } from "react";
import { useParams } from "react-router-dom";

import { QueryError } from "../../components/QueryError";
import { ListSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { useI18n } from "../../i18n/context";
import { ReferencePicker } from "../tables/ReferencePicker";
import { useDatasetSummary } from "../datasets/useDatasets";
import { TimetableDatesHeader } from "./TimetableDatesHeader";
import {
  downloadMyTimetableExcel,
  downloadMyTimetablePdf,
  groupLabel,
  useStopTimetable,
} from "./useTimetable";
import type { RouteDirectionGroup } from "./useTimetable";

/**
 * マイ時刻表（コミュニティバス向け機能）。
 *
 * **複数の停留所・系統を 1 部にまとめる。** 「自宅そばの停留所の朝の上り」
 * 「職場そばの停留所の夕方の下り」のように、利用者ごとに見たい組み合わせは
 * 違う。バス停時刻表と同じ集計（`useStopTimetable`）を使い回し、選んだ
 * 区画だけを PDF にまとめて渡す。
 */

interface MyTimetableEntry {
  stopPk: number;
  stopLabel: string;
  groupKey: string;
  groupLabel: string;
}

function entryKey(
  entry: Pick<MyTimetableEntry, "stopPk" | "groupKey">,
): string {
  return `${entry.stopPk}:${entry.groupKey}`;
}

function AddStopPanel({
  datasetId,
  onAdd,
  existingKeys,
}: {
  datasetId: number;
  onAdd: (entry: MyTimetableEntry) => void;
  existingKeys: Set<string>;
}) {
  const { t } = useI18n();
  const summary = useDatasetSummary(datasetId);
  const [stopPk, setStopPk] = useState<number | null>(null);
  const [stopKeyword, setStopKeyword] = useState("");
  const timetable = useStopTimetable(datasetId, stopPk);

  return (
    <div className="space-y-2 rounded border border-slate-200 p-3 dark:border-slate-800">
      <ReferencePicker
        datasetId={datasetId}
        table="stops"
        profile={summary.data?.dataset.validation_profile ?? undefined}
        emit="pk"
        value={stopKeyword}
        onChange={setStopKeyword}
        onCommit={(value) => setStopPk(Number(value))}
      />

      {timetable.isLoading && (
        <ListSkeleton rows={3} label="時刻表を読み込み中…" />
      )}

      {timetable.isError && (
        <QueryError
          message={t("myTimetable.loadFailed")}
          error={timetable.error}
          onRetry={() => void timetable.refetch()}
          compact
        />
      )}

      {timetable.data && timetable.data.groups.length === 0 && (
        <p className="text-xs text-slate-500 dark:text-slate-400">
          {t("myTimetable.noDepartures")}
        </p>
      )}

      {timetable.data && timetable.data.groups.length > 0 && (
        <ul className="space-y-1">
          {timetable.data.groups.map((group: RouteDirectionGroup) => {
            const key = entryKey({
              stopPk: timetable.data.stop_pk,
              groupKey: group.group_key,
            });
            const added = existingKeys.has(key);
            return (
              <li
                key={key}
                className="flex items-center justify-between gap-2 rounded bg-slate-50 px-2 py-1 text-sm dark:bg-slate-900"
              >
                <span>{groupLabel(group)}</span>
                <button
                  type="button"
                  disabled={added}
                  onClick={() =>
                    onAdd({
                      stopPk: timetable.data.stop_pk,
                      stopLabel:
                        timetable.data.stop_name ?? timetable.data.stop_id,
                      groupKey: group.group_key,
                      groupLabel: groupLabel(group),
                    })
                  }
                  className="rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  {added ? t("myTimetable.added") : t("myTimetable.add")}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export function MyTimetablePage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const toast = useToast();
  const { t } = useI18n();

  const [title, setTitle] = useState(() => t("myTimetable.title"));
  const [entries, setEntries] = useState<MyTimetableEntry[]>([]);
  const [downloading, setDownloading] = useState(false);

  const existingKeys = new Set(entries.map(entryKey));

  const handleAdd = (entry: MyTimetableEntry) => {
    setEntries((current) =>
      existingKeys.has(entryKey(entry)) ? current : [...current, entry],
    );
  };

  const handleRemove = (key: string) => {
    setEntries((current) => current.filter((entry) => entryKey(entry) !== key));
  };

  const handleDownloadPdf = () => {
    setDownloading(true);
    downloadMyTimetablePdf(
      datasetId,
      title,
      entries.map((entry) => ({
        stop_pk: entry.stopPk,
        group_key: entry.groupKey,
      })),
    )
      .catch((error: unknown) => toast.showError(error))
      .finally(() => setDownloading(false));
  };

  const handleDownloadExcel = () => {
    setDownloading(true);
    downloadMyTimetableExcel(
      datasetId,
      title,
      entries.map((entry) => ({
        stop_pk: entry.stopPk,
        group_key: entry.groupKey,
      })),
    )
      .catch((error: unknown) => toast.showError(error))
      .finally(() => setDownloading(false));
  };

  return (
    <div className="space-y-4">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold">{t("myTimetable.title")}</h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {t("myTimetable.lead")}
          </p>
        </div>
        <TimetableDatesHeader namespace="myTimetable" datasetId={datasetId} />
      </header>

      <div>
        <label
          className="block text-sm font-medium"
          htmlFor="my-timetable-title"
        >
          {t("myTimetable.titleLabel")}
        </label>
        <input
          id="my-timetable-title"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          className="mt-1 w-72 rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
        />
      </div>

      <AddStopPanel
        datasetId={datasetId}
        onAdd={handleAdd}
        existingKeys={existingKeys}
      />

      <section className="space-y-2">
        <h2 className="text-sm font-semibold">
          {t("myTimetable.selectedCount", { count: entries.length })}
        </h2>
        {entries.length === 0 ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {t("myTimetable.empty")}
          </p>
        ) : (
          <ul className="divide-y divide-slate-200 dark:divide-slate-800">
            {entries.map((entry) => {
              const key = entryKey(entry);
              return (
                <li
                  key={key}
                  className="flex items-center justify-between gap-2 py-1.5 text-sm"
                >
                  <span>
                    {entry.stopLabel} · {entry.groupLabel}
                  </span>
                  <button
                    type="button"
                    onClick={() => handleRemove(key)}
                    className="rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    {t("myTimetable.remove")}
                  </button>
                </li>
              );
            })}
          </ul>
        )}

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleDownloadPdf}
            disabled={entries.length === 0 || downloading}
            className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            {downloading ? t("myTimetable.creating") : t("myTimetable.createPdf")}
          </button>
          <button
            type="button"
            onClick={handleDownloadExcel}
            disabled={entries.length === 0 || downloading}
            className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            {downloading ? t("myTimetable.creating") : t("myTimetable.createExcel")}
          </button>
        </div>
      </section>
    </div>
  );
}

export default MyTimetablePage;
