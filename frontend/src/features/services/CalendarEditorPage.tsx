import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError, api } from "../../api/client";
import { Icon } from "../../components/Icon";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { firstDayOfMonth, lastDayOfMonth } from "../../lib/dateUtils";
import { describeError } from "../../lib/errors";
import { queryKeys } from "../../lib/queryKeys";
import { useDatasetSummary } from "../datasets/useDatasets";
import { HolidayBulkDialog } from "./HolidayBulkDialog";

/**
 * S-09 Calendar Editor（要件24 / UI 設計 10章）。
 *
 * **運行日の判定はサーバに任せる。** 曜日 × 期間 − 除外 + 追加の合成を
 * 画面で計算すると、Export・Validation・UI の 3 箇所に同じ規則が分散する
 * （API 設計 6-5）。ここは `effective-dates` の結果をそのまま描く。
 */

const WEEKDAYS = [
  { key: "monday", label: "月" },
  { key: "tuesday", label: "火" },
  { key: "wednesday", label: "水" },
  { key: "thursday", label: "木" },
  { key: "friday", label: "金" },
  { key: "saturday", label: "土" },
  { key: "sunday", label: "日" },
] as const;

interface ServiceDetail {
  pk: number;
  service_id: string;
  source: string;
  calendar: (Record<string, number> & { start_date: string; end_date: string }) | null;
  calendar_dates: { date: string; exception_type: number }[];
  trip_count: number;
  version: number;
}

interface EffectiveDates {
  from: string;
  to: string;
  dates: string[];
  count: number;
  excluded: { date: string; reason: string }[];
  added: { date: string; reason: string }[];
}

/** 曜日の表示（`20260803` → `月`）。土日は色を変える。 */
const WEEKDAY_LABELS = ["日", "月", "火", "水", "木", "金", "土"] as const;

function weekdayIndex(key: string): number {
  return new Date(
    Number(key.slice(0, 4)),
    Number(key.slice(4, 6)) - 1,
    Number(key.slice(6, 8)),
  ).getDay();
}

/**
 * 曜日つきの日付（`20260815` → `08/15(土)`）。
 *
 * **日にちだけでは曜日が分からない。** 運行日は曜日で決まるので、
 * 「15 日は土曜なのか」を暦で数え直させないために添える。
 */
function withWeekday(key: string): string {
  if (!/^\d{8}$/.test(key)) return key;
  return `${key.slice(4, 6)}/${key.slice(6, 8)}(${WEEKDAY_LABELS[weekdayIndex(key)]})`;
}

/** 土曜は青、日曜は赤（暦と同じ約束）。 */
function weekdayClass(key: string): string {
  const index = weekdayIndex(key);
  if (index === 6) return "text-[var(--ui-accent)]";
  if (index === 0) return "text-[var(--state-error-text)]";
  return "";
}

export function CalendarEditorPage() {
  const params = useParams<{ ds: string; pk: string }>();
  const datasetId = Number(params.ds);
  const servicePk = Number(params.pk);
  const summary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canEdit = summary.data?.dataset.permissions.edit_gtfs ?? false;
  const toast = useToast();
  const queryClient = useQueryClient();

  const [monthOffset, setMonthOffset] = useState(0);
  const [newDate, setNewDate] = useState("");
  const [exceptionType, setExceptionType] = useState(2);
  const [holidayOpen, setHolidayOpen] = useState(false);

  const detail = useQuery({
    queryKey: queryKeys.serviceDetail(datasetId, servicePk),
    queryFn: () =>
      api.get<ServiceDetail>(`/api/datasets/${datasetId}/services/${servicePk}/detail`),
  });

  const range = { from: firstDayOfMonth(monthOffset), to: lastDayOfMonth(monthOffset) };
  const effective = useQuery({
    queryKey: queryKeys.effectiveDates(datasetId, servicePk, range),
    queryFn: () =>
      api.get<EffectiveDates>(`/api/datasets/${datasetId}/services/${servicePk}/effective-dates`, {
        query: range,
      }),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({
      queryKey: ["dataset", datasetId, "service", servicePk],
    });
    void queryClient.invalidateQueries({ queryKey: queryKeys.tableAll(datasetId, "calendar") });
    void queryClient.invalidateQueries({
      queryKey: queryKeys.tableAll(datasetId, "calendar_dates"),
    });
  };

  const putCalendar = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api.put<ServiceDetail>(`/api/datasets/${datasetId}/services/${servicePk}/calendar`, body),
    onSuccess: invalidate,
  });

  const addDates = useMutation({
    mutationFn: (body: { version: number; dates: { date: string; exception_type: number }[] }) =>
      api.post<ServiceDetail>(
        `/api/datasets/${datasetId}/services/${servicePk}/calendar-dates`,
        body,
      ),
    onSuccess: invalidate,
  });

  const removeDate = useMutation({
    mutationFn: (payload: { date: string; version: number }) =>
      api.delete<ServiceDetail>(
        `/api/datasets/${datasetId}/services/${servicePk}/calendar-dates/${payload.date}`,
        { query: { version: payload.version } },
      ),
    onSuccess: invalidate,
  });

  if (detail.isPending) {
    return (
      <div className="space-y-4">
        <BlockSkeleton lines={5} label="運行日を読み込み中…" />
      </div>
    );
  }
  if (detail.isError || !detail.data) {
    return (
      <div className="space-y-2">
        <p role="alert" className="text-sm text-[var(--state-error-text)]">
          {ApiError.is(detail.error)
            ? describeError(detail.error).message
            : "運行日を読み込めませんでした。"}
        </p>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <button
            type="button"
            onClick={() => void detail.refetch()}
            className="rounded border border-[var(--ui-border)] px-2 py-1 hover:bg-[var(--ui-surface-subtle)]"
          >
            再試行
          </button>
          <Link
            to={`/datasets/${datasetId}/tables/services`}
            className="text-[var(--ui-accent)] hover:underline"
          >
            運行日の一覧へ
          </Link>
          <Link
            to={`/datasets/${datasetId}`}
            className="text-[var(--ui-accent)] hover:underline"
          >
            Dataset の概要へ
          </Link>
        </div>
      </div>
    );
  }

  const service = detail.data;
  const calendar = service.calendar;
  const editable = canEdit;

  const toggleWeekday = (key: string) => {
    if (!calendar) return;
    const next: Record<string, unknown> = { version: service.version };
    for (const day of WEEKDAYS) {
      next[day.key] = day.key === key ? (calendar[day.key] ? 0 : 1) : calendar[day.key];
    }
    next["start_date"] = calendar.start_date;
    next["end_date"] = calendar.end_date;

    putCalendar.mutate(next, {
      onSuccess: () => toast.showSuccess("曜日を更新しました"),
      onError: (error) => toast.showError(error),
    });
  };

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-lg font-semibold">運行日 {service.service_id}</h1>
        <p className="text-sm text-[var(--ui-text-muted)]">
          便 {service.trip_count.toLocaleString()} 件が使用 / 定義元 {service.source}
          {" / "}
          <Link to={`/datasets/${datasetId}/tables/services`} className="hover:underline">
            運行日の一覧
          </Link>
        </p>
      </header>

      {/* --- 曜日と期間 ---------------------------------------------------- */}
      <section className="rounded border border-[var(--ui-border)] p-3">
        <h2 className="mb-2 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
          曜日・期間（calendar.txt）
        </h2>

        {calendar === null ? (
          <p className="text-sm text-[var(--ui-text-muted)]">
            曜日設定はありません（例外日だけで運行する形です）。
          </p>
        ) : (
          <>
            <div className="flex flex-wrap gap-1">
              {WEEKDAYS.map((day) => (
                <button
                  key={day.key}
                  type="button"
                  disabled={!editable || putCalendar.isPending}
                  onClick={() => toggleWeekday(day.key)}
                  className={`h-8 w-8 rounded text-sm ${
                    calendar[day.key]
                      ? "bg-[var(--ui-accent)] text-white"
                      : "border border-[var(--ui-border)] text-[var(--ui-text-muted)]"
                  } disabled:opacity-60`}
                >
                  {day.label}
                </button>
              ))}
            </div>
            <p className="mt-2 text-xs text-[var(--ui-text-muted)]">
              期間: {calendar.start_date} 〜 {calendar.end_date}
            </p>
          </>
        )}

        {putCalendar.isError && (
          <p className="mt-2 text-xs text-[var(--state-error-text)]">
            {ApiError.is(putCalendar.error)
              ? describeError(putCalendar.error).message
              : "更新できませんでした。"}
          </p>
        )}
      </section>

      {/* --- 例外日 -------------------------------------------------------- */}
      <section className="rounded border border-[var(--ui-border)] p-3">
        <div className="mb-2 flex items-center gap-2">
          <h2 className="text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
            例外日（calendar_dates.txt）
          </h2>
          {/* **祝日を 1 日ずつ入れさせない。** 平日ダイヤの運休と休日ダイヤの
              追加運行を 1 回で入れる（年 16 日 × 2 運行日の作業） */}
          {editable && (
            <button
              type="button"
              onClick={() => setHolidayOpen(true)}
              title="日本の祝日を取得して、運休・追加運行としてまとめて入れます"
              className="ml-auto rounded border border-[var(--ui-border)] px-2 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
            >
              祝日をまとめて設定
            </button>
          )}
        </div>

        {editable && (
          <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
            <input
              value={newDate}
              onChange={(event) => setNewDate(event.target.value)}
              placeholder="YYYYMMDD"
              className="w-32 rounded border border-[var(--ui-border)] px-2 py-1 bg-[var(--ui-surface)]"
            />
            <select
              value={exceptionType}
              onChange={(event) => setExceptionType(Number(event.target.value))}
              className="rounded border border-[var(--ui-border)] px-1 py-1 bg-[var(--ui-surface)]"
            >
              <option value={2}>運休にする</option>
              <option value={1}>運行にする</option>
            </select>
            <button
              type="button"
              disabled={!/^\d{8}$/.test(newDate) || addDates.isPending}
              onClick={() =>
                addDates.mutate(
                  {
                    version: service.version,
                    dates: [{ date: newDate, exception_type: exceptionType }],
                  },
                  {
                    onSuccess: () => {
                      setNewDate("");
                      toast.showSuccess("例外日を登録しました");
                    },
                    onError: (error) => toast.showError(error),
                  },
                )
              }
              className="rounded bg-[var(--ui-accent)] px-2 py-1 text-white disabled:opacity-50"
            >
              追加
            </button>
          </div>
        )}

        {service.calendar_dates.length === 0 ? (
          <p className="text-sm text-[var(--ui-text-muted)]">例外日はありません。</p>
        ) : (
          <ul className="flex flex-wrap gap-2 text-sm">
            {service.calendar_dates.map((item) => (
              <li
                key={item.date}
                className={`inline-flex items-center gap-1 rounded px-2 py-0.5 ${
                  item.exception_type === 2
                    ? "bg-[var(--state-error-bg)] text-[var(--state-error-text)]"
                    : "bg-[var(--state-success-bg)] text-[var(--state-success-text)]"
                }`}
              >
                <span className="tabular-nums">
                  {item.date.slice(0, 4)}-{item.date.slice(4, 6)}-{item.date.slice(6, 8)}
                </span>
                <span className="text-xs">
                  ({WEEKDAY_LABELS[weekdayIndex(item.date)]}){" "}
                  {item.exception_type === 2 ? "運休" : "運行"}
                </span>
                {editable && (
                  <button
                    type="button"
                    aria-label={`${item.date} を削除`}
                    disabled={removeDate.isPending}
                    onClick={() =>
                      removeDate.mutate(
                        { date: item.date, version: service.version },
                        { onError: (error) => toast.showError(error) },
                      )
                    }
                    className="ml-1"
                  >
                    ✕
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* --- 運行日の展開（サーバが合成した結果）--------------------------- */}
      <section className="rounded border border-[var(--ui-border)] p-3">
        <div className="mb-2 flex items-center gap-2">
          <h2 className="text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
            運行日
          </h2>
          <div className="ml-auto flex items-center gap-1 text-sm">
            <button
              type="button"
              onClick={() => setMonthOffset((value) => value - 1)}
              aria-label="前の月"
              className="rounded border border-[var(--ui-border)] px-1.5"
            >
              <Icon name="chevronLeft" size={14} />
            </button>
            <span className="tabular-nums">
              {range.from.slice(0, 4)}-{range.from.slice(4, 6)}
            </span>
            <button
              type="button"
              onClick={() => setMonthOffset((value) => value + 1)}
              aria-label="次の月"
              className="rounded border border-[var(--ui-border)] px-1.5"
            >
              <Icon name="chevronRight" size={14} />
            </button>
          </div>
        </div>

        {effective.data && (
          <>
            <p className="text-sm">
              この月の運行日: <strong>{effective.data.count}</strong> 日
            </p>
            <ul className="mt-1 flex flex-wrap gap-1 text-xs">
              {effective.data.dates.map((date) => (
                <li
                  key={date}
                  className={`rounded bg-[var(--state-neutral-bg)] px-1.5 py-0.5 tabular-nums bg-[var(--ui-surface-subtle)] ${weekdayClass(date)}`}
                >
                  {Number(date.slice(6, 8))}
                  <span className="ml-0.5 text-[10px]">({WEEKDAY_LABELS[weekdayIndex(date)]})</span>
                </li>
              ))}
            </ul>
            {effective.data.excluded.length > 0 && (
              <p className="mt-2 text-xs text-[var(--state-error-text)]">
                例外で運休:{" "}
                {effective.data.excluded.map((item) => withWeekday(item.date)).join("、")}
              </p>
            )}
            {effective.data.added.length > 0 && (
              <p className="mt-1 text-xs text-[var(--state-success-text)]">
                例外で運行: {effective.data.added.map((item) => withWeekday(item.date)).join("、")}
              </p>
            )}
          </>
        )}
      </section>
      {holidayOpen && (
        <HolidayBulkDialog
          datasetId={datasetId}
          currentServicePk={servicePk}
          defaultFrom={service.calendar?.start_date ?? firstDayOfMonth(0)}
          defaultTo={service.calendar?.end_date ?? lastDayOfMonth(11)}
          onClose={() => setHolidayOpen(false)}
          onApplied={() => setHolidayOpen(false)}
        />
      )}
    </div>
  );
}
