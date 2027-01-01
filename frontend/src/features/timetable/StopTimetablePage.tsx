import { useState } from "react";
import { useParams } from "react-router-dom";

import { QueryError } from "../../components/QueryError";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { useI18n } from "../../i18n/context";
import { ReferencePicker } from "../tables/ReferencePicker";
import { useDatasetSummary } from "../datasets/useDatasets";
import { TimetableDatesHeader } from "./TimetableDatesHeader";
import type { DayPattern, RouteDirectionGroup } from "./useTimetable";
import {
  downloadStopTimetableExcel,
  downloadStopTimetablePdf,
  groupLabel,
  useStopTimetable,
} from "./useTimetable";

/**
 * バス停時刻表（コミュニティバス向け機能）。
 *
 * **停留所を 1 つ選ぶと、そこを通る便が系統・方向・運行日パターンごとに
 * 出る。** バス停ポールに貼る掲示物と同じ形（時 | 分の並び）で見せ、その
 * まま PDF にできるようにする。
 */

function HourTable({ patterns }: { patterns: DayPattern[] }) {
  const { t, locale } = useI18n();
  const seconds = new Intl.NumberFormat(locale, { style: "unit", unit: "second" });
  const minutes = new Intl.NumberFormat(locale, { style: "unit", unit: "minute" });
  return (
    <div className="space-y-3">
      {patterns.map((pattern) => (
        <div key={pattern.label}>
          <p className="text-xs font-medium text-slate-600 dark:text-slate-400">
            {pattern.label}
          </p>
          <table className="mt-1 w-full max-w-md border-collapse text-sm">
            <tbody>
              {pattern.hours.map((block) => (
                <tr
                  key={block.hour}
                  className="border-b border-slate-100 dark:border-slate-800"
                >
                  <td className="w-10 py-1 pr-2 text-right font-mono tabular-nums text-slate-500">
                    {block.hour}
                  </td>
                  <td className="py-1 font-mono tabular-nums">
                    {block.departures.map((d, index) => (
                      <span
                        key={`${d.trip_pk}-${index}`}
                        className="mr-2 inline-block"
                      >
                        {String(d.minute).padStart(2, "0")}
                        {d.note_symbol && (
                          <sup className="text-amber-600 dark:text-amber-400">
                            {d.note_symbol}
                          </sup>
                        )}
                      </span>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {(pattern.headways ?? []).map((period) => (
            <p key={`${period.start_time}-${period.end_time}-${period.headway_secs}`} className="mt-1 text-sm">
              {t("stopTimetable.headway", {
                start: period.start_time,
                end: period.end_time,
                interval: period.headway_secs % 60 === 0
                  ? minutes.format(period.headway_secs / 60)
                  : seconds.format(period.headway_secs),
              })}
            </p>
          ))}
        </div>
      ))}
    </div>
  );
}

function GroupCard({ group }: { group: RouteDirectionGroup }) {
  return (
    <section className="rounded border border-slate-200 p-3 dark:border-slate-800">
      <h2 className="text-sm font-semibold">{groupLabel(group)}</h2>
      <div className="mt-2">
        <HourTable patterns={group.day_patterns} />
      </div>
      {group.notes.length > 0 && (
        <ul className="mt-2 space-y-0.5 text-xs text-slate-500 dark:text-slate-400">
          {group.notes.map((note) => (
            <li key={note.symbol}>
              {note.symbol} {note.text}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function StopTimetablePage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const toast = useToast();
  const { t } = useI18n();
  const summary = useDatasetSummary(datasetId);

  const [stopPk, setStopPk] = useState<number | null>(null);
  const [stopKeyword, setStopKeyword] = useState("");
  const [downloading, setDownloading] = useState(false);

  const timetable = useStopTimetable(datasetId, stopPk);

  const handleDownloadPdf = () => {
    if (!timetable.data) return;
    setDownloading(true);
    downloadStopTimetablePdf(
      datasetId,
      timetable.data.stop_pk,
      timetable.data.stop_id,
    )
      .catch((error: unknown) => toast.showError(error))
      .finally(() => setDownloading(false));
  };

  const handleDownloadExcel = () => {
    if (!timetable.data) return;
    setDownloading(true);
    downloadStopTimetableExcel(
      datasetId,
      timetable.data.stop_pk,
      timetable.data.stop_id,
    )
      .catch((error: unknown) => toast.showError(error))
      .finally(() => setDownloading(false));
  };

  return (
    <div className="space-y-4">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold">{t("stopTimetable.title")}</h1>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {t("stopTimetable.lead")}
          </p>
        </div>
        <TimetableDatesHeader namespace="stopTimetable" datasetId={datasetId} />
      </header>

      <div className="flex items-center gap-2">
        <ReferencePicker
          datasetId={datasetId}
          table="stops"
          profile={summary.data?.dataset.validation_profile ?? undefined}
          emit="pk"
          value={stopKeyword}
          onChange={setStopKeyword}
          onCommit={(value) => setStopPk(Number(value))}
        />
        {timetable.data && (
          <>
            <button
              type="button"
              onClick={handleDownloadPdf}
              disabled={downloading}
              className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
            >
              {downloading
                ? t("stopTimetable.creating")
                : t("stopTimetable.downloadPdf")}
            </button>
            <button
              type="button"
              onClick={handleDownloadExcel}
              disabled={downloading}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              {downloading
                ? t("stopTimetable.creating")
                : t("stopTimetable.downloadExcel")}
            </button>
          </>
        )}
      </div>

      {stopPk === null && (
        <p className="text-sm text-slate-500 dark:text-slate-400">
          {t("stopTimetable.pickStopHint")}
        </p>
      )}

      {timetable.isLoading && (
        <BlockSkeleton lines={5} label="時刻表を読み込み中…" />
      )}

      {timetable.isError && (
        <QueryError
          message={t("stopTimetable.loadFailed")}
          error={timetable.error}
          onRetry={() => void timetable.refetch()}
        />
      )}

      {timetable.data && (
        <div className="space-y-3">
          <h2 className="text-base font-medium">
            {timetable.data.stop_name ?? timetable.data.stop_id}
          </h2>
          {timetable.data.groups.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">
              {t("stopTimetable.noDepartures")}
            </p>
          ) : (
            timetable.data.groups.map((group) => (
              <GroupCard key={group.group_key} group={group} />
            ))
          )}
        </div>
      )}
    </div>
  );
}

export default StopTimetablePage;
