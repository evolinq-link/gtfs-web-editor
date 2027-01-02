import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { Icon } from "../../components/Icon";
import { QueryError } from "../../components/QueryError";
import { ListSkeleton } from "../../components/Skeleton";
import { useI18n } from "../../i18n/context";
import type { MessageKey } from "../../i18n/context";
import { READING_LANGUAGE, useMissingReadings } from "../readings/useReadings";
import { useDatasetSummary } from "./useDatasets";

/**
 * GTFS作成（コミュニティバス向け機能）。
 *
 * **作る順のおすすめを 1 画面にする。** GTFS はテーブル間に依存があり
 * （便は路線・運行日・停留所がすべて無いと作れない）、その順に並べて
 * リンクを貼るだけで「次に何をすればいいか」が分かる。設定済みの項目には
 * チェックを付け、迷わず続きから再開できるようにする。
 *
 * 判定は既にある値の**再利用**にとどめる（このためだけの新しい状態は
 * 持たない）。行数（`row_counts`）・運賃の判定方式・読み仮名の欠落件数・
 * 検証結果・出力履歴は、いずれも各画面が既に使っている値である。
 */

interface FareSummary {
  method: "none" | "flat" | "zone" | "mixed";
}

interface ExportRow {
  id: number;
  status: string;
}

interface Step {
  key: string;
  titleKey: MessageKey;
  detailKey: MessageKey;
  to: string;
  done: boolean;
  optional?: boolean;
}

function StepRow({ step, index }: { step: Step; index: number }) {
  const { t } = useI18n();
  return (
    <li className="flex items-start gap-3 rounded border border-[var(--ui-border)] p-3">
      <span
        className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${
          step.done
            ? "bg-[var(--state-success-bg)] text-[var(--state-success-text)]"
            : "bg-[var(--state-neutral-bg)] text-[var(--ui-text-muted)] bg-[var(--ui-surface-subtle)] dark:text-[var(--ui-disabled-text)]"
        }`}
        aria-hidden="true"
      >
        {step.done ? <Icon name="check" size={14} /> : index + 1}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{t(step.titleKey)}</span>
          {step.optional && (
            <span className="rounded bg-[var(--state-neutral-bg)] px-1.5 py-0.5 text-xs text-[var(--ui-text-muted)] bg-[var(--ui-surface-subtle)] dark:text-[var(--ui-disabled-text)]">
              {t("creationChecklist.optional")}
            </span>
          )}
          <span
            className={`text-xs ${
              step.done
                ? "text-[var(--state-success-text)]"
                : "text-[var(--ui-disabled-text)] dark:text-[var(--ui-text-muted)]"
            }`}
          >
            {step.done
              ? t("creationChecklist.done")
              : t("creationChecklist.pending")}
          </span>
        </div>
        <p className="mt-0.5 text-sm text-[var(--ui-text-muted)]">
          {t(step.detailKey)}
        </p>
      </div>
      <Link
        to={step.to}
        className="shrink-0 rounded border border-[var(--ui-border)] px-2 py-1 text-xs hover:bg-[var(--ui-surface-subtle)]"
      >
        {t("creationChecklist.goTo")}
      </Link>
    </li>
  );
}

export function CreationChecklistPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const { t } = useI18n();

  const summary = useDatasetSummary(datasetId);
  const rowCounts = summary.data?.row_counts ?? {};

  const fareSummary = useQuery({
    queryKey: ["dataset", datasetId, "fares", "summary"],
    queryFn: () =>
      api.get<FareSummary>(`/api/datasets/${datasetId}/fares/summary`),
  });
  const missingReadings = useMissingReadings(datasetId, {
    language: READING_LANGUAGE,
  });
  const exports = useQuery({
    queryKey: ["dataset", datasetId, "exports"],
    queryFn: () => api.get<ExportRow[]>(`/api/datasets/${datasetId}/exports`),
  });

  if (summary.isError) {
    return (
      <QueryError
        message={t("creationChecklist.loadFailed")}
        error={summary.error}
        onRetry={() => void summary.refetch()}
      />
    );
  }

  if (
    summary.isPending ||
    fareSummary.isPending ||
    missingReadings.isPending ||
    exports.isPending
  ) {
    return (
      <div className="space-y-4">
        <ListSkeleton rows={6} label="作成手順を読み込み中…" />
      </div>
    );
  }

  const base = `/datasets/${datasetId}`;
  const steps: Step[] = [
    {
      key: "agency",
      titleKey: "creationChecklist.stepAgency",
      detailKey: "creationChecklist.stepAgencyDetail",
      to: `${base}/tables/agency`,
      done: (rowCounts.agency ?? 0) > 0,
    },
    {
      key: "stops",
      titleKey: "creationChecklist.stepStops",
      detailKey: "creationChecklist.stepStopsDetail",
      to: `${base}/tables/stops`,
      done: (rowCounts.stops ?? 0) > 0,
    },
    {
      key: "services",
      titleKey: "creationChecklist.stepServices",
      detailKey: "creationChecklist.stepServicesDetail",
      to: `${base}/tables/services`,
      done: (rowCounts.services ?? 0) > 0,
    },
    {
      key: "calendar",
      titleKey: "creationChecklist.stepCalendar",
      detailKey: "creationChecklist.stepCalendarDetail",
      to: `${base}/tables/calendar`,
      done: (rowCounts.calendar ?? 0) > 0,
    },
    {
      key: "calendar_dates",
      titleKey: "creationChecklist.stepCalendarDates",
      detailKey: "creationChecklist.stepCalendarDatesDetail",
      to: `${base}/tables/calendar_dates`,
      done: (rowCounts.calendar_dates ?? 0) > 0,
      optional: true,
    },
    {
      key: "routes",
      titleKey: "creationChecklist.stepRoutes",
      detailKey: "creationChecklist.stepRoutesDetail",
      to: `${base}/tables/routes`,
      done: (rowCounts.routes ?? 0) > 0,
    },
    {
      key: "trips",
      titleKey: "creationChecklist.stepTrips",
      detailKey: "creationChecklist.stepTripsDetail",
      to: `${base}/tables/trips`,
      done: (rowCounts.trips ?? 0) > 0 && (rowCounts.stop_times ?? 0) > 0,
    },
    {
      // **便を作ったあとにする。** 形状は便の停留所から作るのが基本の流れに
      // なった（Shape Editor の「選んだ便の停留所を直線で結ぶ」）。便が
      // まだ無い段階では結ぶ対象が無く、手順として意味を持たない。
      key: "shapes",
      titleKey: "creationChecklist.stepShapes",
      detailKey: "creationChecklist.stepShapesDetail",
      to: `${base}/tables/shapes`,
      done: (rowCounts.shapes ?? 0) > 0,
      optional: true,
    },
    {
      key: "fares",
      titleKey: "creationChecklist.stepFares",
      detailKey: "creationChecklist.stepFaresDetail",
      to: `${base}/fares`,
      done: (fareSummary.data?.method ?? "none") !== "none",
    },
    {
      key: "readings",
      titleKey: "creationChecklist.stepReadings",
      detailKey: "creationChecklist.stepReadingsDetail",
      to: `${base}/readings`,
      done: (missingReadings.data?.total ?? 1) === 0,
    },
    {
      key: "validation",
      titleKey: "creationChecklist.stepValidation",
      detailKey: "creationChecklist.stepValidationDetail",
      to: `${base}/validation`,
      done:
        summary.data?.validation.latest_run_id !== null &&
        summary.data?.validation.latest_run_id !== undefined &&
        summary.data.validation.error_count === 0,
    },
    {
      key: "export",
      titleKey: "creationChecklist.stepExport",
      detailKey: "creationChecklist.stepExportDetail",
      to: `${base}/export`,
      done: (exports.data?.length ?? 0) > 0,
    },
  ];

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-lg font-semibold">
          {t("creationChecklist.title")}
        </h1>
        <p className="text-sm text-[var(--ui-text-muted)]">
          {t("creationChecklist.lead")}
        </p>
      </header>

      <ol className="space-y-2">
        {steps.map((step, index) => (
          <StepRow key={step.key} step={step} index={index} />
        ))}
      </ol>
    </div>
  );
}

export default CreationChecklistPage;
