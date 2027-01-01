import { useState } from "react";

import { ApiError } from "../../api/client";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { describeError } from "../../lib/errors";
import { useTripMap } from "../map/useGeoData";
import { GTFS_TIME_PATTERN } from "../tables/useRowEditing";
import { useTripRow } from "./useTripRow";
import { useCopyTrip } from "./useTripEdit";

/**
 * 時刻を秒へ。**24 時間超をそのまま扱う**（`25:30:00` → 91800）。
 *
 * `TripEditorPage.tsx` / `StopTimesEditor.tsx` にも同じ関数がある。時刻
 * 文字列 1 本を秒に変換するだけの小さな処理で、共有するほどの複雑さが
 * 無いため、画面ごとに持たせている。
 */
function toSeconds(value: string): number | null {
  if (!GTFS_TIME_PATTERN.test(value.trim())) return null;
  const parts = value.trim().split(":").map(Number);
  const [hours = 0, minutes = 0, seconds = 0] = parts;
  return hours * 3600 + minutes * 60 + seconds;
}

/**
 * Trip 複製ダイアログ（UI 設計 8-1）。
 *
 * **便編集画面と便の一覧（GTFS テーブル編集画面の `trips`）の両方から、同じ
 * 手順で開けるようにする。** 白紙から埋めるより、似た便を複製して時刻だけ
 * 直すほうが早いことが多い（要件18）。呼び出し元が便の情報を持っていない
 * 場合でも使えるよう、便 ID・1 番目の停留所の出発時刻・version はここで
 * 自分で取得する。
 */
export function CopyTripDialog({
  datasetId,
  tripPk,
  onClose,
  onCopied,
}: {
  datasetId: number;
  tripPk: number;
  onClose: () => void;
  onCopied: (pk: number, tripId: string) => void;
}) {
  const tripMap = useTripMap(datasetId, tripPk);
  const { version, loading } = useTripRow(datasetId, tripPk);
  const tripId = tripMap.data?.trip.trip_id ?? "";
  const firstDeparture = tripMap.data?.stops[0]?.departure_time ?? null;

  const copy = useCopyTrip(datasetId);
  const [newTripId, setNewTripId] = useState("");
  // **既定は元の便と同じ時刻（ずらさない）。** 「複製元の間隔で新しい便を作る」
  // 操作の要点は、利用者が分数を計算するのではなく、1 番目の停留所の
  // 新しい出発時刻を打つだけで済むこと（残りの停車は同じ間隔でずれる）
  const [newDeparture, setNewDeparture] = useState(firstDeparture ?? "");
  const [copyFrequencies, setCopyFrequencies] = useState(true);

  const originalSeconds = firstDeparture !== null ? toSeconds(firstDeparture) : null;
  const newSeconds = toSeconds(newDeparture);
  const timeError =
    firstDeparture === null
      ? null
      : newSeconds === null
        ? "H:MM:SS で入力してください（24 時間超も可）"
        : null;
  const deltaSeconds =
    originalSeconds !== null && newSeconds !== null ? newSeconds - originalSeconds : null;

  return (
    <ConfirmDialog
      open
      title={tripId ? `便 ${tripId} を複製` : "便を複製"}
      confirmLabel="複製する"
      busy={copy.isPending || loading || tripMap.isPending}
      disabledReason={
        version === null || tripMap.isPending
          ? "便の情報を取得しています…"
          : timeError !== null
            ? timeError
            : null
      }
      onCancel={onClose}
      onConfirm={() => {
        if (version === null || timeError !== null) return;
        copy.mutate(
          {
            tripPk,
            version,
            new_trip_id: newTripId.trim() || null,
            copy_frequencies: copyFrequencies,
            delta_seconds: deltaSeconds && deltaSeconds !== 0 ? deltaSeconds : null,
          },
          {
            onSuccess: (result) => onCopied(result.trip.pk, result.trip["trip_id"] as string),
          },
        );
      }}
    >
      <div className="space-y-2 text-sm">
        <label className="block">
          新しい便 ID
          <input
            value={newTripId}
            onChange={(event) => setNewTripId(event.target.value)}
            placeholder={`${tripId}_copy（空欄なら自動採番）`}
            className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
          />
        </label>
        {firstDeparture === null ? (
          <p className="rounded border border-amber-200 bg-amber-50 px-2 py-1 text-xs text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
            この便には停車がまだ無いため、時刻を合わせた複製はできません。停車を追加してから
            お試しください（そのままの時刻で複製されます）。
          </p>
        ) : (
          <label className="block">
            新しい 1 番目の停留所の出発時刻
            <input
              type="text"
              inputMode="numeric"
              aria-invalid={timeError !== null}
              value={newDeparture}
              onChange={(event) => setNewDeparture(event.target.value)}
              className={`mt-0.5 w-full rounded border px-2 py-1 tabular-nums ${
                timeError ? "border-rose-500" : "border-slate-300 dark:border-slate-700"
              } dark:bg-slate-900`}
            />
            {timeError ? (
              <span className="block text-xs text-rose-700 dark:text-rose-400">{timeError}</span>
            ) : (
              <span className="text-xs text-slate-500 dark:text-slate-400">
                元は {firstDeparture}。
                {deltaSeconds !== null && deltaSeconds !== 0
                  ? `残りの停車も同じ間隔で ${deltaSeconds > 0 ? "後ろ" : "前"}へずらします。`
                  : "同じ時刻のまま複製します。"}
              </span>
            )}
          </label>
        )}
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={copyFrequencies}
            onChange={(event) => setCopyFrequencies(event.target.checked)}
          />
          運行頻度（frequencies）も複製する
        </label>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          運行日（service）と形状（shape）は<strong>元の便と共有</strong>します。
        </p>
        {copy.isError && (
          <p className="rounded border border-rose-200 bg-rose-50 px-2 py-1 text-xs text-rose-800 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200">
            {ApiError.is(copy.error) ? describeError(copy.error).message : "複製できませんでした。"}
          </p>
        )}
      </div>
    </ConfirmDialog>
  );
}

export default CopyTripDialog;
