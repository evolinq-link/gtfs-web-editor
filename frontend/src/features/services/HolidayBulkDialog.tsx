import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api } from "../../api/client";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { useTableRows } from "../tables/useTableData";

/**
 * 祝日をまとめて例外日に入れるダイアログ（要件12 / UI 設計 7章）。
 *
 * **年 16 日 × 2 運行日を手で入れさせない。** 実務の単位は「平日ダイヤは運休、
 * 休日ダイヤは追加運行」なので、2 つの運行日を 1 回の操作で扱う（サーバ側で
 * 1 トランザクション。片方だけ入ると、その日はどちらのダイヤも走らない）。
 *
 * **当てる前に必ず一覧を見せる。** 何日入るのか・どの日なのかを見ないまま
 * 運休を入れる操作は怖くて使えない。日付と名前（元日・成人の日…）を出す。
 */
interface HolidayItem {
  date: string;
  name: string;
  kind: string;
}

interface ServiceRow {
  pk: number;
  service_id?: unknown;
}

function formatDate(value: string): string {
  if (!/^\d{8}$/.test(value)) return value;
  return `${value.slice(0, 4)}/${value.slice(4, 6)}/${value.slice(6, 8)}`;
}

export function HolidayBulkDialog({
  datasetId,
  currentServicePk,
  defaultFrom,
  defaultTo,
  onClose,
  onApplied,
}: {
  datasetId: number;
  /**
   * いま開いている運行日。既定で「運休にする側」に置く。
   * 特定の運行日に紐付かない入口（calendar_dates 表からの一括設定）から
   * 開く場合は省略でき、その場合は両方とも未選択から始まる。
   */
  currentServicePk?: number;
  /** 既定の期間。曜日設定の有効期間を渡す（無ければ今年）。 */
  defaultFrom: string;
  defaultTo: string;
  onClose: () => void;
  onApplied: () => void;
}) {
  const toast = useToast();
  const queryClient = useQueryClient();

  const [from, setFrom] = useState(defaultFrom);
  const [to, setTo] = useState(defaultTo);
  const [includeYearEnd, setIncludeYearEnd] = useState(false);
  const [closedPk, setClosedPk] = useState<number | "">(currentServicePk ?? "");
  const [openPk, setOpenPk] = useState<number | "">("");

  const valid = /^\d{8}$/.test(from) && /^\d{8}$/.test(to) && from <= to;

  // 運行日の選択肢。**一覧 API をそのまま使う**（別の入口を作らない）
  const services = useTableRows(datasetId, "services", "services", { pageSize: 200 });

  const holidays = useQuery({
    queryKey: ["dataset", datasetId, "holidays", { from, to, includeYearEnd }],
    queryFn: () =>
      api.get<{ items: HolidayItem[] }>(`/api/datasets/${datasetId}/holidays`, {
        query: { from, to, include_year_end: includeYearEnd },
      }),
    enabled: valid,
    retry: false,
  });

  const apply = useMutation({
    mutationFn: () =>
      api.post<{ dates: HolidayItem[]; services: { service_id: string }[] }>(
        `/api/datasets/${datasetId}/holiday-exceptions`,
        {
          from,
          to,
          include_year_end: includeYearEnd,
          closed_service_pk: closedPk === "" ? null : closedPk,
          open_service_pk: openPk === "" ? null : openPk,
        },
      ),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      const names = result.services.map((item) => item.service_id).join(" / ");
      toast.showSuccess(`祝日 ${result.dates.length} 日を設定しました`, names);
      onApplied();
    },
    onError: (error) => toast.showError(error),
  });

  const options = ((services.data?.items ?? []) as ServiceRow[]).map((row) => ({
    pk: row.pk,
    label: typeof row.service_id === "string" ? row.service_id : `#${row.pk}`,
  }));

  const count = holidays.data?.items.length ?? 0;
  const nothingChosen = closedPk === "" && openPk === "";
  const sameChosen = closedPk !== "" && closedPk === openPk;

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/40 p-4">
      <div className="max-h-full w-full max-w-2xl overflow-y-auto rounded bg-white p-4 shadow-xl dark:bg-slate-900">
        <h2 className="text-base font-semibold">祝日をまとめて設定</h2>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          日本の祝日を取得して、
          <strong>平日ダイヤは運休（2）・休日ダイヤは追加運行（1）</strong>
          として一度に入れます。既にある例外日は上書きします。
        </p>

        {/* --- 期間 --------------------------------------------------------- */}
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <label className="flex items-center gap-1">
            期間
            <input
              value={from}
              onChange={(event) => setFrom(event.target.value)}
              placeholder="YYYYMMDD"
              className="w-28 rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
            />
          </label>
          〜
          <input
            value={to}
            onChange={(event) => setTo(event.target.value)}
            placeholder="YYYYMMDD"
            className="w-28 rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
          />
          <label className="ml-2 flex items-center gap-1 text-xs">
            <input
              type="checkbox"
              checked={includeYearEnd}
              onChange={(event) => setIncludeYearEnd(event.target.checked)}
            />
            年末年始（12/29〜1/3）も含める
          </label>
        </div>
        {!valid && (
          <p className="mt-1 text-xs text-rose-700 dark:text-rose-400">
            期間は YYYYMMDD で、開始日が終了日より後にならないように指定してください。
          </p>
        )}

        {/* --- 対象の運行日 -------------------------------------------------- */}
        <div className="mt-3 grid gap-2 sm:grid-cols-2">
          <label className="text-xs">
            <span className="text-slate-600 dark:text-slate-300">運休にする運行日（平日）</span>
            <select
              value={closedPk}
              onChange={(event) =>
                setClosedPk(event.target.value === "" ? "" : Number(event.target.value))
              }
              className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
            >
              <option value="">（なし）</option>
              {options.map((item) => (
                <option key={item.pk} value={item.pk}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs">
            <span className="text-slate-600 dark:text-slate-300">追加運行にする運行日（休日）</span>
            <select
              value={openPk}
              onChange={(event) =>
                setOpenPk(event.target.value === "" ? "" : Number(event.target.value))
              }
              className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
            >
              <option value="">（なし）</option>
              {options.map((item) => (
                <option key={item.pk} value={item.pk}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        {sameChosen && (
          <p className="mt-1 text-xs text-rose-700 dark:text-rose-400">
            同じ運行日を運休と追加運行の両方には指定できません。
          </p>
        )}

        {/* --- 何が入るか --------------------------------------------------- */}
        <div className="mt-3 rounded border border-slate-200 p-2 dark:border-slate-800">
          <div className="flex items-center gap-2">
            <h3 className="text-xs font-semibold text-slate-500 dark:text-slate-400">
              入る日（{count} 日）
            </h3>
            <button
              type="button"
              onClick={() => void holidays.refetch()}
              disabled={!valid || holidays.isFetching}
              className="ml-auto rounded border border-slate-300 px-2 py-0.5 text-xs dark:border-slate-700"
            >
              {holidays.isFetching ? "取得中…" : "取り直す"}
            </button>
          </div>

          {/* **取得できないことを黙って 0 件にしない。** 運休のはずの日が
              運行のまま出力されるため、理由と代わりの手段を出す */}
          {holidays.isError ? (
            <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
              {ApiError.is(holidays.error)
                ? describeError(holidays.error).message
                : "祝日を取得できませんでした。"}
              <br />
              例外日は下の欄から 1 日ずつ手で入れられます。
            </p>
          ) : holidays.isFetching ? (
            <p className="mt-1 text-xs text-slate-500">取得中…</p>
          ) : count === 0 ? (
            <p className="mt-1 text-xs text-slate-500">この期間に祝日はありません。</p>
          ) : (
            <ul className="mt-1 flex flex-wrap gap-1 text-xs">
              {holidays.data?.items.map((item) => (
                <li
                  key={item.date}
                  className={`rounded px-1.5 py-0.5 ${
                    item.kind === "year_end"
                      ? "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200"
                      : "bg-slate-100 dark:bg-slate-800"
                  }`}
                  title={
                    item.kind === "year_end" ? "年末年始（法定祝日ではありません）" : item.name
                  }
                >
                  {formatDate(item.date)} {item.name}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="mt-4 flex items-center gap-2">
          <button
            type="button"
            onClick={() => apply.mutate()}
            disabled={!valid || count === 0 || nothingChosen || sameChosen || apply.isPending}
            className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            {apply.isPending ? "設定中…" : `${count} 日を設定する`}
          </button>
          <button
            type="button"
            onClick={onClose}
            disabled={apply.isPending}
            className="rounded border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700"
          >
            閉じる
          </button>
          {nothingChosen && (
            <span className="text-xs text-slate-500 dark:text-slate-400">
              運行日を少なくとも 1 つ選んでください。
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
