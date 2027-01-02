import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { ApiError } from "../../api/client";
import { TableSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { ReferencePicker } from "../tables/ReferencePicker";
import { useTripStopTimes } from "../tables/useTableData";
import { validateStopTimeOrder, validateTimes } from "./stopTimeEdit";
import { useReplaceStopTimes } from "./useTripEdit";

/**
 * 停車列の並べ替え・追加・削除（trip と stop_times を同じ画面で編集する）。
 *
 * **一括置換（`PUT .../stop-times`）は全置換である。** 送った配列に無い列は
 * 消える。一覧の表には出さない列（乗車・降車・走行距離）も、既存行を読んだ
 * ときの値をそのまま持ち回って送り返す — 停車を 1 つ動かしただけで、他の
 * 停車の「電話予約が必要」のような設定が消えることを避けるため。
 *
 * `stop_sequence` は送らない（配列の順で 1 起点に採番される / API 設計 6-4）。
 * 並べ替えは行の並びを動かすだけでよい。
 */
interface Row {
  key: string;
  /** 既存行の pk。新しく足した行は null（まだ保存されていない）。 */
  pk: number | null;
  stopPk: number | null;
  stopLabel: string;
  arrival: string;
  departure: string;
  headsign: string;
  timepoint: boolean;
  // 表には出さないが持ち回る値
  pickupType: number | null;
  dropOffType: number | null;
  shapeDistTraveled: number | null;
}

let nextRowKey = 0;
function makeRow(partial: Partial<Row> = {}): Row {
  return {
    key: `row-${nextRowKey++}`,
    pk: null,
    stopPk: null,
    stopLabel: "",
    arrival: "",
    departure: "",
    headsign: "",
    // 既定は「正確」。ダイヤ通りに秒まで決まっているのが通常であり、
    // 空欄のまま出力すると外部バリデータ（MobilityData 等）に指摘される。
    timepoint: true,
    pickupType: 0,
    dropOffType: 0,
    shapeDistTraveled: null,
    ...partial,
  };
}

function numberOrNull(value: unknown): number | null {
  return value === null || value === undefined ? null : Number(value);
}

function textOf(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function StopTimesEditor({
  datasetId,
  tripPk,
  tripVersion,
  onCancel,
  onSaved,
}: {
  datasetId: number;
  tripPk: number;
  /** 親 Trip の version（stop_times は自分の version を持たない）。 */
  tripVersion: number | null;
  onCancel: () => void;
  onSaved: (count: number) => void;
}) {
  const toast = useToast();
  const stopTimes = useTripStopTimes(datasetId, tripPk);
  const replace = useReplaceStopTimes(datasetId);

  const [rows, setRows] = useState<Row[] | null>(null);
  // **複数選んで一度に外す。** 急行便・区間便のように、全停車の便を複製した
  // うえで通過する停留所をまとめて外す作業を想定している（1 件ずつ ✕ を
  // 押す手間を避ける）
  const [selected, setSelected] = useState<Set<string>>(new Set());

  // **1 ページ（最大 200 件）を超える便は、ここでは開かない。**
  // 保存は全置換（`PUT .../stop-times`）であり、1 ページぶんしか読んでいない
  // まま保存すると、読めなかった残りの停車を消してしまう。`has_more` が
  // 立っていたら安全側に倒し、専用の表（キーセットページングで全件扱える）へ
  // 誘導する。実務でこれに当たるのは非常に長い便だけである。
  const truncated = stopTimes.data?.has_more === true;

  // **データが届いたら 1 度だけ初期状態を作る。** 取り直すたびに作り直すと、
  // 編集中の内容（並べ替え・追加した行）が読み込みのたびに消える
  useEffect(() => {
    if (rows !== null || stopTimes.data === undefined || truncated) return;
    setRows(
      stopTimes.data.items.map((item) => {
        const stop = item["stop_id"] as { pk?: number; stop_id?: string; stop_name?: string } | null;
        return makeRow({
          pk: Number(item.pk),
          stopPk: stop?.pk ?? null,
          stopLabel: stop ? String(stop.stop_name ?? stop.stop_id ?? "") : "",
          arrival: textOf(item["arrival_time"]),
          departure: textOf(item["departure_time"]),
          headsign: textOf(item["stop_headsign"]),
          timepoint: item["timepoint"] === 1,
          pickupType: numberOrNull(item["pickup_type"]),
          dropOffType: numberOrNull(item["drop_off_type"]),
          shapeDistTraveled: numberOrNull(item["shape_dist_traveled"]),
        });
      }),
    );
  }, [stopTimes.data, rows, truncated]);

  const update = (key: string, patch: Partial<Row>) =>
    setRows((previous) =>
      previous ? previous.map((row) => (row.key === key ? { ...row, ...patch } : row)) : previous,
    );

  const removeRow = (key: string) => {
    setRows((previous) => previous?.filter((row) => row.key !== key) ?? previous);
    setSelected((previous) => {
      if (!previous.has(key)) return previous;
      const next = new Set(previous);
      next.delete(key);
      return next;
    });
  };

  const toggleSelected = (key: string, checked: boolean) =>
    setSelected((previous) => {
      const next = new Set(previous);
      if (checked) next.add(key);
      else next.delete(key);
      return next;
    });

  const allSelected = (rows ?? []).length > 0 && (rows ?? []).every((row) => selected.has(row.key));

  const toggleSelectAll = (checked: boolean) =>
    setSelected(checked ? new Set((rows ?? []).map((row) => row.key)) : new Set());

  const removeSelected = () => {
    setRows((previous) => previous?.filter((row) => !selected.has(row.key)) ?? previous);
    setSelected(new Set());
  };

  const moveRow = (index: number, direction: -1 | 1) =>
    setRows((previous) => {
      if (!previous) return previous;
      const target = index + direction;
      if (target < 0 || target >= previous.length) return previous;
      const next = [...previous];
      const [moved] = next.splice(index, 1);
      if (moved === undefined) return previous;
      next.splice(target, 0, moved);
      return next;
    });

  const addRow = () => setRows((previous) => [...(previous ?? []), makeRow()]);

  const rowErrors = useMemo(() => {
    const errors = new Map<string, string>();
    const list = rows ?? [];
    for (const row of list) {
      if (row.stopPk === null) {
        errors.set(row.key, "停留所を選んでください。");
        continue;
      }
      const times = validateTimes(row.arrival, row.departure);
      const message = times.arrival ?? times.departure;
      if (message !== null) errors.set(row.key, message);
    }
    // 停車順に対して前の出発より前の到着は保存できない（サーバでも拒否）
    for (const [index, message] of validateStopTimeOrder(list)) {
      const row = list[index];
      if (row && !errors.has(row.key)) errors.set(row.key, message);
    }
    return errors;
  }, [rows]);

  const empty = (rows ?? []).length === 0;
  const canSave = rows !== null && !empty && rowErrors.size === 0 && tripVersion !== null;

  const save = () => {
    if (!canSave || rows === null || tripVersion === null) return;
    replace.mutate(
      {
        tripPk,
        version: tripVersion,
        stop_times: rows.map((row) => ({
          stop_pk: row.stopPk,
          arrival_time: row.arrival.trim(),
          departure_time: row.departure.trim(),
          stop_headsign: row.headsign.trim() || null,
          timepoint: row.timepoint ? 1 : 0,
          // 表に出していない値もそのまま送り返す（全置換で消さないため）
          pickup_type: row.pickupType,
          drop_off_type: row.dropOffType,
          shape_dist_traveled: row.shapeDistTraveled,
        })),
      },
      {
        onSuccess: (result) => onSaved(result.stop_times),
        onError: (error) => toast.showError(error),
      },
    );
  };

  if (stopTimes.isPending) {
    return <TableSkeleton rows={5} columns={5} label="停車列を読み込み中…" />;
  }
  if (stopTimes.isError) {
    return (
      <p className="text-sm text-rose-700 dark:text-rose-400">
        {ApiError.is(stopTimes.error)
          ? describeError(stopTimes.error).message
          : "停車列を取得できませんでした。"}
      </p>
    );
  }
  if (truncated) {
    return (
      <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
        <p>
          この便は停車が 200 件を超えるため、この画面では編集できません。保存はすべての
          停車をまとめて置き換える操作であり、1 ページぶんしか読めないまま保存すると
          読み切れなかった残りの停車を消してしまいます。
        </p>
        <Link
          to={`/datasets/${datasetId}/tables/stop_times?f=trip_id_pk:eq:${tripPk}`}
          className="mt-1 inline-block text-sky-700 underline dark:text-sky-400"
        >
          停車時刻の表を開く
        </Link>
      </div>
    );
  }
  if (rows === null) {
    return <TableSkeleton rows={5} columns={5} label="停車列を読み込み中…" />;
  }

  return (
    <div className="space-y-2">
      <div className="overflow-x-auto rounded border border-slate-200 dark:border-slate-800">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-left dark:bg-slate-900">
            <tr>
              <th className="px-2 py-1.5">
                <input
                  type="checkbox"
                  aria-label="すべての停車を選択"
                  checked={allSelected}
                  onChange={(event) => toggleSelectAll(event.target.checked)}
                />
              </th>
              <th className="px-2 py-1.5">順</th>
              <th className="px-2 py-1.5">停留所</th>
              <th className="px-2 py-1.5">到着</th>
              <th className="px-2 py-1.5">出発</th>
              <th className="px-2 py-1.5">時刻点</th>
              <th className="px-2 py-1.5">行先表示</th>
              <th className="px-2 py-1.5" />
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => {
              const error = rowErrors.get(row.key);
              return (
                <tr
                  key={row.key}
                  className={`border-t border-slate-100 dark:border-slate-800 ${
                    error
                      ? "bg-rose-50 dark:bg-rose-950"
                      : selected.has(row.key)
                        ? "bg-sky-50 dark:bg-sky-950"
                        : ""
                  }`}
                >
                  <td className="px-2 py-1">
                    <input
                      type="checkbox"
                      aria-label={`順 ${index + 1} を選択`}
                      checked={selected.has(row.key)}
                      onChange={(event) => toggleSelected(row.key, event.target.checked)}
                    />
                  </td>
                  <td className="px-2 py-1 tabular-nums text-slate-500 dark:text-slate-400">
                    {index + 1}
                  </td>
                  <td className="min-w-[12rem] px-2 py-1">
                    <ReferencePicker
                      datasetId={datasetId}
                      table="stops"
                      emit="pk"
                      value={row.stopPk !== null ? String(row.stopPk) : ""}
                      valueLabel={row.stopLabel}
                      onChange={(value) => update(row.key, { stopPk: value ? Number(value) : null })}
                    />
                  </td>
                  <td className="px-2 py-1">
                    <input
                      type="text"
                      inputMode="numeric"
                      aria-label={`順 ${index + 1} の到着時刻`}
                      value={row.arrival}
                      onChange={(event) => update(row.key, { arrival: event.target.value })}
                      className="w-24 rounded border border-slate-300 px-1 py-0.5 tabular-nums dark:border-slate-700 dark:bg-slate-900"
                    />
                  </td>
                  <td className="px-2 py-1">
                    <input
                      type="text"
                      inputMode="numeric"
                      aria-label={`順 ${index + 1} の出発時刻`}
                      value={row.departure}
                      onChange={(event) => update(row.key, { departure: event.target.value })}
                      className="w-24 rounded border border-slate-300 px-1 py-0.5 tabular-nums dark:border-slate-700 dark:bg-slate-900"
                    />
                  </td>
                  <td className="px-2 py-1 text-center">
                    <input
                      type="checkbox"
                      aria-label={`順 ${index + 1} を時刻点にする`}
                      checked={row.timepoint}
                      onChange={(event) => update(row.key, { timepoint: event.target.checked })}
                    />
                  </td>
                  <td className="px-2 py-1">
                    <input
                      type="text"
                      value={row.headsign}
                      onChange={(event) => update(row.key, { headsign: event.target.value })}
                      className="w-full rounded border border-slate-300 px-1 py-0.5 dark:border-slate-700 dark:bg-slate-900"
                    />
                  </td>
                  <td className="whitespace-nowrap px-2 py-1 text-right">
                    <span className="inline-flex gap-1">
                      <button
                        type="button"
                        onClick={() => moveRow(index, -1)}
                        disabled={index === 0}
                        aria-label={`順 ${index + 1} を上へ`}
                        title="上へ"
                        className="rounded border border-slate-300 px-1.5 text-xs disabled:opacity-30 dark:border-slate-700"
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        onClick={() => moveRow(index, 1)}
                        disabled={index === rows.length - 1}
                        aria-label={`順 ${index + 1} を下へ`}
                        title="下へ"
                        className="rounded border border-slate-300 px-1.5 text-xs disabled:opacity-30 dark:border-slate-700"
                      >
                        ↓
                      </button>
                      <button
                        type="button"
                        onClick={() => removeRow(row.key)}
                        aria-label={`順 ${index + 1} を削除`}
                        title="この停車を削除"
                        className="rounded border border-rose-300 px-1.5 text-xs text-rose-700 dark:border-rose-800 dark:text-rose-400"
                      >
                        ✕
                      </button>
                    </span>
                    {error && (
                      <span className="mt-0.5 block text-xs text-rose-700 dark:text-rose-400">
                        {error}
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
            {empty && (
              <tr>
                <td colSpan={8} className="px-2 py-4 text-center text-slate-500">
                  停車がありません。「＋ 停車を追加」から作ってください。
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={addRow}
          className="rounded border border-slate-300 px-2 py-1 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          ＋ 停車を追加
        </button>
        <button
          type="button"
          onClick={removeSelected}
          disabled={selected.size === 0}
          title={
            selected.size === 0
              ? "外す停留所を選んでください"
              : "選んだ停車をまとめて外します（急行便・区間便を作るときなど）"
          }
          className="rounded border border-rose-300 px-2 py-1 text-xs text-rose-700 disabled:opacity-40 dark:border-rose-800 dark:text-rose-400"
        >
          選択した停留所を外す{selected.size > 0 ? `（${selected.size} 件）` : ""}
        </button>
        <span className="text-xs text-slate-500 dark:text-slate-400">
          乗車・降車・走行距離はここでは変えません（既存の値のまま保存されます）。急行や
          区間便は、この便を複製してから通過する停留所を選んで外すと作れます。
        </span>
      </div>

      <div className="flex items-center gap-2 border-t border-slate-200 pt-2 dark:border-slate-800">
        <button
          type="button"
          onClick={onCancel}
          disabled={replace.isPending}
          className="rounded border border-slate-300 px-3 py-1.5 text-sm disabled:opacity-50 dark:border-slate-700"
        >
          取消
        </button>
        <button
          type="button"
          onClick={save}
          disabled={!canSave || replace.isPending}
          title={
            empty
              ? "少なくとも 1 件の停車が必要です"
              : rowErrors.size > 0
                ? "誤りのある行があります"
                : undefined
          }
          className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
        >
          {replace.isPending ? "保存中…" : `この内容で保存する（${rows.length} 件）`}
        </button>
        {replace.isError && (
          <span className="text-xs text-rose-700 dark:text-rose-400">
            {ApiError.is(replace.error)
              ? describeError(replace.error).message
              : "保存できませんでした。"}
          </span>
        )}
      </div>
    </div>
  );
}
