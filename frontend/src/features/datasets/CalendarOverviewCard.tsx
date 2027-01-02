import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { Skeleton } from "../../components/Skeleton";

import { ApiError, api } from "../../api/client";
import { QueryError } from "../../components/QueryError";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { disabledReason } from "../../lib/permissionReason";

/**
 * 運行日カレンダー（概要の下 / UI 設計 3-2）。
 *
 * **「この日はどの路線が走るのか」を暦で確かめる画面。** 曜日設定と例外日を
 * 別々に読んでも、実際にどの日が動くのかは頭の中で合成することになる。
 * サーバ側で合成した結果（`calendar-overview`）を 1 か月ぶんずつ描く。
 *
 * **起点は常に今日。** 以前は GTFS の有効期間の開始日を起点にしていたが、
 * 未来日付の改正（施行前のダイヤ）だと「今見たい月」から離れてしまい、
 * 前へ/次へで辿り着くまでが使いにくかった。カレンダーアプリの一般的な
 * 感覚（開けば今月が出る）に合わせる。
 *
 * 対象の運行日を選ぶと、日をクリックして**運行 / 運休を直せる**。
 * どの運行日を直しているのかが常に画面に出ている形にした（日ごとに選ばせると、
 * 押した後で「どれを直したのか」が分からなくなる）。
 */
interface OverviewRoute {
  pk: number;
  route_id: string;
  name: string;
  trip_count: number;
  /** その日その路線を動かしている運行日（路線で絞ったときに使う）。 */
  service_pks?: number[];
}

interface OverviewDay {
  date: string;
  weekday: number;
  services: { pk: number; service_id: string; state: string }[];
  routes: OverviewRoute[];
  trip_count: number;
}

interface Overview {
  from: string;
  to: string;
  /** Dataset にある路線（**期間に依らず同じ並び**）。絞り込みの選択肢に使う。 */
  routes: OverviewRoute[];
  services: { pk: number; service_id: string; version: number }[];
  days: OverviewDay[];
}

interface HolidayItem {
  date: string;
  name: string;
  /** `"holiday"` = 法定の祝日。`"year_end"` は既定では取得しない（年末年始）。 */
  kind: string;
}

const WEEK_LABELS = ["月", "火", "水", "木", "金", "土", "日"];
const MONTHS_SHOWN = 1;

function toKey(value: Date): string {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${year}${month}${day}`;
}

/** 表示する月の先頭（`offset` は 1 か月単位でずらす）。 */
function startMonth(anchor: Date, offset: number): Date {
  return new Date(anchor.getFullYear(), anchor.getMonth() + offset * MONTHS_SHOWN, 1);
}

/** その月のマス（月曜始まり。前後の空きは null）。 */
function monthCells(month: Date): (string | null)[] {
  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const last = new Date(month.getFullYear(), month.getMonth() + 1, 0);
  // `getDay()` は日曜=0。月曜始まりへ寄せる
  const lead = (first.getDay() + 6) % 7;

  const cells: (string | null)[] = Array.from({ length: lead }, () => null);
  for (let day = 1; day <= last.getDate(); day += 1) {
    cells.push(toKey(new Date(month.getFullYear(), month.getMonth(), day)));
  }
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

export function CalendarOverviewCard({
  datasetId,
  readonly,
  canEdit,
}: {
  datasetId: number;
  readonly: boolean;
  /**
   * この Dataset の所属 Project で `edit_gtfs` を持つか。**呼び出し元から
   * 渡す。** グローバルな `usePermission()` はシステム管理者かどうかしか
   * 見ておらず、Project 内ロール（owner/editor）を反映しない（設計書 E-11）。
   */
  canEdit: boolean;
}) {
  const toast = useToast();
  const queryClient = useQueryClient();

  const [offset, setOffset] = useState(0);
  const [targetPk, setTargetPk] = useState<number | "">("");
  const [routePk, setRoutePk] = useState<number | "">("");
  const [selected, setSelected] = useState<string | null>(null);

  // 開いている間は固定する（日をまたいでも表示中の月がずれない）
  const anchor = useMemo(() => new Date(), []);
  const months = useMemo(() => {
    const base = startMonth(anchor, offset);
    return Array.from(
      { length: MONTHS_SHOWN },
      (_, index) => new Date(base.getFullYear(), base.getMonth() + index, 1),
    );
  }, [anchor, offset]);

  const range = useMemo(() => {
    // `months` は必ず MONTHS_SHOWN 個あるが、型としては空を許すので落とし所を作る
    const first = months[0] ?? new Date();
    const last = months[months.length - 1] ?? first;
    return {
      from: toKey(new Date(first.getFullYear(), first.getMonth(), 1)),
      to: toKey(new Date(last.getFullYear(), last.getMonth() + 1, 0)),
    };
  }, [months]);

  const overview = useQuery({
    queryKey: ["dataset", datasetId, "calendar-overview", range],
    queryFn: () =>
      api.get<Overview>(`/api/datasets/${datasetId}/calendar-overview`, { query: range }),
  });

  const byDate = useMemo(() => {
    const map = new Map<string, OverviewDay>();
    for (const day of overview.data?.days ?? []) map.set(day.date, day);
    return map;
  }, [overview.data]);

  /**
   * 日本の祝日（内閣府の CSV から取得。取得元は既存の `holiday_service`）。
   *
   * **運行日カレンダーとは別に問い合わせる。** 祝日の出どころは外部（内閣府の
   * CSV）で、届かないことがある（503 `HOLIDAY_SOURCE_UNAVAILABLE`）。運行日
   * カレンダー自体はその出どころに依らないので、祝日だけ取れなくてもカレンダー
   * は普通に使える形にする（1 つの問い合わせに混ぜない）。
   *
   * 年末年始（`include_year_end`）は既定で含めない — 法定の祝日ではないため。
   */
  const holidays = useQuery({
    queryKey: ["dataset", datasetId, "holidays", range],
    queryFn: () =>
      api.get<{ items: HolidayItem[] }>(`/api/datasets/${datasetId}/holidays`, {
        query: range,
      }),
    retry: false,
  });

  const holidayByDate = useMemo(() => {
    const map = new Map<string, HolidayItem>();
    for (const item of holidays.data?.items ?? []) map.set(item.date, item);
    return map;
  }, [holidays.data]);

  const target = overview.data?.services.find((item) => item.pk === targetPk);

  const reason = disabledReason("edit_gtfs", canEdit, { readonly });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
  };

  /** 例外日を入れる（運行 1 / 運休 2）。 */
  const setException = useMutation({
    mutationFn: (payload: { date: string; exceptionType: number }) =>
      api.post(`/api/datasets/${datasetId}/services/${targetPk}/calendar-dates`, {
        version: target?.version ?? 0,
        dates: [{ date: payload.date, exception_type: payload.exceptionType }],
      }),
    onSuccess: invalidate,
    onError: (error) => toast.showError(error),
  });

  /** 例外日を消す（曜日設定どおりに戻す）。 */
  const clearException = useMutation({
    mutationFn: (value: string) =>
      api.delete(`/api/datasets/${datasetId}/services/${targetPk}/calendar-dates/${value}`, {
        query: { version: target?.version ?? 0 },
      }),
    onSuccess: invalidate,
    onError: (error) => toast.showError(error),
  });

  if (overview.isError) {
    return (
      <QueryError
        message="カレンダーを取得できませんでした。"
        error={overview.error}
        onRetry={() => void overview.refetch()}
      />
    );
  }

  const busy = setException.isPending || clearException.isPending;
  const selectedDay = selected ? byDate.get(selected) : undefined;

  /**
   * 路線で絞ったときの、その日に走る路線。
   *
   * **絞り込みでサーバへ投げ直さない。** 応答が日ごとの路線を持っているので、
   * 同じデータから絞れる（取り直すのは月を送ったときだけ）。
   */
  const routesOf = (day: OverviewDay | undefined): OverviewRoute[] => {
    const routes = day?.routes ?? [];
    if (routePk === "") return routes;
    return routes.filter((route) => route.pk === routePk);
  };

  /** その日に「見ている対象」が動くか（路線で絞っていればその路線が走るか）。 */
  const isRunning = (day: OverviewDay | undefined): boolean => routesOf(day).length > 0;

  const tripsOf = (day: OverviewDay | undefined): number =>
    routesOf(day).reduce((total, route) => total + route.trip_count, 0);

  /**
   * そのマスの状態を言葉にする（マスに文字を出さないぶん、ここに残す）。
   *
   * **運休と「便が無い」を混ぜない。** 運行日は動いているのに便が 1 つも無い
   * 状態は、作りかけのデータで起きる。原因の違う 2 つを同じ言葉にしない。
   */
  const reasonOf = (day: OverviewDay | undefined): string => {
    const base = (() => {
      if (isRunning(day)) return `${tripsOf(day)} 便 / ${routesOf(day).length} 路線`;
      if (routePk !== "") return "この路線はこの日走りません";
      if ((day?.services.length ?? 0) > 0) return "運行日はありますが、走る便がありません";
      return "運休（動く運行日がありません）";
    })();
    const holiday = day ? holidayByDate.get(day.date) : undefined;
    return holiday ? `${base} / 祝日: ${holiday.name}` : base;
  };

  /** いま選んでいる運行日の、その日の状態。 */
  const stateOfTarget = (day: OverviewDay | undefined): "running" | "closed" =>
    day?.services.some((item) => item.pk === targetPk) ? "running" : "closed";

  return (
    <section className="rounded border border-slate-200 p-3 dark:border-slate-800">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">運行日カレンダー</h2>
        {/* **祝日は日付を赤字で表す。** 運行するかどうかとは別の情報なので、
            マスの色（運行 / 運休）を変えず、日付の色と名前だけで示す */}
        <span className="text-xs text-rose-700 dark:text-rose-400">祝日は日付を赤字で表示</span>
        {holidays.isError && (
          <span className="text-xs text-amber-700 dark:text-amber-400">
            （
            {ApiError.is(holidays.error)
              ? describeError(holidays.error).message
              : "祝日を取得できませんでした"}
            。カレンダー自体は使えます）
          </span>
        )}

        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            onClick={() => setOffset(offset - 1)}
            className="rounded border border-slate-300 px-2 py-0.5 text-xs dark:border-slate-700"
          >
            ← 前の月
          </button>
          <button
            type="button"
            onClick={() => setOffset(0)}
            disabled={offset === 0}
            title="今月に戻る"
            className="rounded border border-slate-300 px-2 py-0.5 text-xs disabled:opacity-40 dark:border-slate-700"
          >
            今月
          </button>
          <button
            type="button"
            onClick={() => setOffset(offset + 1)}
            className="rounded border border-slate-300 px-2 py-0.5 text-xs dark:border-slate-700"
          >
            次の月 →
          </button>
        </div>
      </div>

      {/* --- 絞り込み ------------------------------------------------------ */}
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
        <label className="flex items-center gap-1">
          路線
          <select
            value={routePk}
            onChange={(event) =>
              setRoutePk(event.target.value === "" ? "" : Number(event.target.value))
            }
            className="rounded border border-slate-300 px-1 py-0.5 dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">すべての路線</option>
            {(overview.data?.routes ?? []).map((route) => (
              <option key={route.pk} value={route.pk}>
                {route.name}
              </option>
            ))}
          </select>
        </label>
        {routePk !== "" && (
          <span className="text-slate-500 dark:text-slate-400">
            この路線が走る日だけを運行として塗ります。
          </span>
        )}
      </div>

      {/* --- 直す対象 ------------------------------------------------------ */}
      <div className="mt-1 flex flex-wrap items-center gap-2 text-xs">
        <label className="flex items-center gap-1">
          直す運行日
          <select
            value={targetPk}
            onChange={(event) => {
              setTargetPk(event.target.value === "" ? "" : Number(event.target.value));
              setSelected(null);
            }}
            className="rounded border border-slate-300 px-1 py-0.5 dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">（選ばない・見るだけ）</option>
            {(overview.data?.services ?? []).map((item) => (
              <option key={item.pk} value={item.pk}>
                {item.service_id}
              </option>
            ))}
          </select>
        </label>
        {targetPk === "" ? (
          <span className="text-slate-500 dark:text-slate-400">
            運行日を選ぶと、日をクリックして運行 / 運休を切り替えられます。
          </span>
        ) : reason ? (
          <span className="text-slate-500 dark:text-slate-400">{reason}</span>
        ) : (
          <span className="text-slate-500 dark:text-slate-400">
            日をクリックして、下のラジオで切り替えます。運休の日も押せます。
          </span>
        )}
      </div>

      {/* --- 暦 ------------------------------------------------------------ */}
      {/* **幅は使える領域いっぱいに広げ、マスの高さは幅から決める。** 固定幅だと
          広い画面で余白ばかりになる。高さは横幅の 9%（1 マス ≒ 横幅の 1/7 に
          対して少し低め）とし、狭い画面でも読める下限と、広すぎる画面で縦に
          伸びすぎない上限を付ける（`cqw` = この枠の幅の 1%） */}
      {overview.isPending ? (
        <div className="@container mt-3 w-full" role="status">
          <span className="sr-only">運行日カレンダーを読み込み中…</span>
          <Skeleton className="h-72 w-full" />
        </div>
      ) : (
      <div className="@container mt-3 w-full">
        {months.map((month) => (
          <div key={`${month.getFullYear()}-${month.getMonth()}`}>
            <h3 className="mb-1 text-sm font-semibold text-slate-600 dark:text-slate-300">
              {month.getFullYear()} 年 {month.getMonth() + 1} 月
            </h3>
            <div className="grid grid-cols-7 gap-px bg-slate-200 text-xs dark:bg-slate-800">
              {WEEK_LABELS.map((label, index) => (
                <div
                  key={label}
                  className={`bg-slate-50 px-1 py-1 text-center dark:bg-slate-900 ${
                    index === 5
                      ? "text-sky-700 dark:text-sky-400"
                      : index === 6
                        ? "text-rose-700 dark:text-rose-400"
                        : ""
                  }`}
                >
                  {label}
                </div>
              ))}

              {monthCells(month).map((key, index) => {
                if (key === null) {
                  return (
                    <div
                      key={`empty-${index}`}
                      className="min-h-[clamp(4.5rem,9cqw,8rem)] bg-slate-50 dark:bg-slate-950"
                    />
                  );
                }

                const day = byDate.get(key);
                const running = isRunning(day);
                const visibleRoutes = routesOf(day);
                const holiday = holidayByDate.get(key);

                const isTarget = targetPk !== "" && stateOfTarget(day) === "running";
                const chosen = selected === key;
                const label = `${key.slice(0, 4)}/${key.slice(4, 6)}/${key.slice(6, 8)}`;

                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setSelected(chosen ? null : key)}
                    // **運休の日も押せる**（例外で運行にするため）。ただし中身は
                    // 出さない — 休みのマスに路線名が並ぶと、動く日が埋もれる
                    className={`min-w-0 min-h-[clamp(4.5rem,9cqw,8rem)] px-1.5 py-1 text-left align-top ${
                      running
                        ? "bg-white hover:bg-sky-50 dark:bg-slate-900 dark:hover:bg-sky-950"
                        : "bg-slate-300 text-slate-600 hover:bg-slate-400 dark:bg-slate-800 dark:text-slate-400 dark:hover:bg-slate-700"
                    } ${chosen ? "ring-2 ring-sky-500" : ""}`}
                    // **運休の日は文字を出さない。** そのぶん、日付と理由は
                    // マウスを載せたときと読み上げに残す（押す先が分からなくならない）
                    title={`${label} ${reasonOf(day)}`}
                    aria-label={`${label} ${reasonOf(day)}`}
                  >
                    <span className="flex items-center gap-1">
                      {/* **祝日は日付の色で示す。** 運行するかどうか（マスの色）とは
                          別の軸の情報なので、マスの色は変えず数字だけ赤くする */}
                      <span
                        className={`font-medium ${
                          holiday ? "text-rose-700 dark:text-rose-400" : ""
                        }`}
                      >
                        {Number(key.slice(6, 8))}
                      </span>
                      {/* **動く日にだけ印を付ける。** 運休の日に灰色の点を置くと、
                          休みのマスが読むものだらけになる（見たいのは動く日である） */}
                      {isTarget && (
                        <span aria-hidden className="text-emerald-600 dark:text-emerald-400">
                          ●
                        </span>
                      )}
                    </span>

                    {/* **色だけで区別しない。** 祝日は名前も出す（読み上げにも残る） */}
                    {holiday && (
                      <span
                        className="mt-0.5 block truncate text-[11px] text-rose-700 dark:text-rose-400"
                        title={holiday.name}
                      >
                        {holiday.name}
                      </span>
                    )}

                    {/* **路線名をマスの中に出す。** 便数だけでは「どの路線が
                        走る日か」が分からない。多いときは残数を出す */}
                    {/* **色だけで区別しない。** 運休は文字でも書く（路線名は出さない）。
                        路線で絞っているときは「この路線は走らない」ことを指す */}
                    {!running && (
                      <span className="mt-0.5 block leading-tight text-[11px]">
                        {routePk === "" ? "運休" : "運行なし"}
                      </span>
                    )}

                    {running && (
                      <span className="mt-0.5 block min-w-0 overflow-hidden leading-tight">
                        {visibleRoutes.slice(0, 3).map((route) => (
                          <span
                            key={route.pk}
                            className="block w-full min-w-0 truncate"
                            style={{ whiteSpace: "nowrap" }}
                            title={route.name}
                          >
                            {route.name.replace(/\s+/g, " ").trim()}
                            {routePk !== "" && (
                              <span className="ml-1 text-slate-500 dark:text-slate-400">
                                {route.trip_count} 便
                              </span>
                            )}
                          </span>
                        ))}
                        {visibleRoutes.length > 3 && (
                          <span className="block text-slate-500 dark:text-slate-400">
                            ほか {visibleRoutes.length - 3} 路線
                          </span>
                        )}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>
      )}

      {/* --- 選んだ日 ------------------------------------------------------ */}
      {selected && (
        <div className="mt-3 rounded border border-sky-200 bg-sky-50 p-2 text-xs dark:border-sky-900 dark:bg-sky-950">
          <div className="flex flex-wrap items-center gap-2">
            <strong>
              {selected.slice(0, 4)}/{selected.slice(4, 6)}/{selected.slice(6, 8)}
            </strong>
            {holidayByDate.get(selected) && (
              <span className="text-rose-700 dark:text-rose-400">
                祝日: {holidayByDate.get(selected)?.name}
              </span>
            )}
            <span>
              {isRunning(selectedDay)
                ? `${tripsOf(selectedDay)} 便 / ${routesOf(selectedDay).length} 路線`
                : routePk === ""
                  ? "動いている運行日はありません"
                  : "この路線はこの日走りません"}
            </span>
            <button
              type="button"
              onClick={() => setSelected(null)}
              className="ml-auto rounded border border-slate-300 px-2 py-0.5 dark:border-slate-700"
            >
              閉じる
            </button>
          </div>

          {(selectedDay?.services.length ?? 0) > 0 && (
            <p className="mt-1">
              運行日:{" "}
              {(routePk === ""
                ? (selectedDay?.services ?? [])
                : // 路線で絞っているときは、**その路線を動かしている運行日**だけ出す
                  (selectedDay?.services ?? []).filter((item) =>
                    routesOf(selectedDay).some((route) =>
                      (route.service_pks ?? []).includes(item.pk),
                    ),
                  )
              )
                .map(
                  (item) => `${item.service_id}${item.state === "added" ? "（例外で運行）" : ""}`,
                )
                .join("、") || "（この路線を動かしている運行日はありません）"}
            </p>
          )}
          {routesOf(selectedDay).length > 0 && (
            <p className="mt-0.5">
              路線:{" "}
              {routesOf(selectedDay)
                .map((route) => `${route.name}（${route.trip_count} 便）`)
                .join("、")}
            </p>
          )}

          {/* --- 切り替え（対象を選んでいるときだけ）-------------------------- */}
          {targetPk === "" ? (
            <p className="mt-1 text-slate-600 dark:text-slate-300">
              上の「直す運行日」を選ぶと、この日を運行 / 運休に切り替えられます。
            </p>
          ) : (
            <fieldset className="mt-2" disabled={reason !== null || busy}>
              <legend className="text-slate-600 dark:text-slate-300">
                {target?.service_id} のこの日
              </legend>
              <div className="mt-1 flex flex-wrap items-center gap-3">
                <label className="flex items-center gap-1">
                  <input
                    type="radio"
                    name="day-state"
                    checked={stateOfTarget(selectedDay) === "running"}
                    onChange={() =>
                      setException.mutate(
                        { date: selected, exceptionType: 1 },
                        { onSuccess: () => toast.showSuccess("運行に切り替えました") },
                      )
                    }
                  />
                  運行する（1）
                </label>
                <label className="flex items-center gap-1">
                  <input
                    type="radio"
                    name="day-state"
                    checked={stateOfTarget(selectedDay) === "closed"}
                    onChange={() =>
                      setException.mutate(
                        { date: selected, exceptionType: 2 },
                        { onSuccess: () => toast.showSuccess("運休に切り替えました") },
                      )
                    }
                  />
                  運休する（2）
                </label>
                {/* **やり直せる出口を置く。** 例外を消せば曜日設定どおりに戻る */}
                <button
                  type="button"
                  onClick={() =>
                    clearException.mutate(selected, {
                      onSuccess: () => toast.showSuccess("例外を消しました（曜日設定どおり）"),
                    })
                  }
                  className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40 dark:border-slate-700"
                >
                  例外を消す
                </button>
                {busy && <span className="text-slate-500">保存中…</span>}
              </div>
              <p className="mt-1 text-slate-500 dark:text-slate-400">
                切り替えは <code>calendar_dates.txt</code> の例外日として保存されます。曜日
                そのものを変えるには{" "}
                <Link
                  to={`/datasets/${datasetId}/services/${targetPk}`}
                  className="text-sky-700 underline dark:text-sky-400"
                >
                  運行日エディタ
                </Link>{" "}
                を使ってください。
              </p>
            </fieldset>
          )}
        </div>
      )}

      {overview.isFetching && !overview.isPending && (
        <div role="status" className="mt-2">
          <span className="sr-only">運行日の概要を読み込み中…</span>
          <Skeleton className="h-3 w-40" />
        </div>
      )}
    </section>
  );
}
