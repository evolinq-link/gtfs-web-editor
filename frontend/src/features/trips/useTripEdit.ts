import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { TableRow } from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";

/**
 * Trip の複製・時刻シフト（要件17 / 18）。
 *
 * 時刻シフトは **`dry_run` で 1 度呼び、結果を見せてから確定させる**
 * （UI 設計 8-2）。24 時間超をまたぐ結果は直感に反するため、確認なしで
 * 書き換えない。
 */

export interface TripCopyResult {
  trip: TableRow;
  copied: { stop_times: number; frequencies: number };
  id_generation: { rule: string; attempts: number };
}

export interface TripFromStopsResult {
  trip: TableRow;
  stop_times: number;
}

/**
 * 地図で選んだ停留所から便を作る。
 *
 * 停車時刻（到着・出発）は空欄で作られ、時刻は作成後に便編集で入れる。
 * 便と停車はサーバ側で 1 トランザクションなので、失敗時に便だけ残らない。
 */
export function useCreateTripFromStops(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      trip_id: string;
      route_pk: number;
      service_pk: number;
      trip_headsign?: string | null;
      direction_id?: number | null;
      shape_pk?: number | null;
      stop_pks: number[];
    }) =>
      api.post<TripFromStopsResult>(`/api/datasets/${datasetId}/trips/from-stops`, payload),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.dataset(datasetId) }),
        queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "references"] }),
      ]),
  });
}

export interface TimeShiftResult {
  dry_run: boolean;
  delta_seconds: number;
  affected: { stop_times: number; frequencies: number };
  preview: {
    stop_sequence: number;
    stop_name: string | null;
    arrival_time: { before: string; after: string };
    departure_time: { before: string; after: string };
  }[];
  preview_truncated: boolean;
  warnings: { code: string; message: string }[];
  applied: boolean;
  trip_version: number | null;
}

function invalidateTrip(
  queryClient: ReturnType<typeof useQueryClient>,
  datasetId: number,
  tripPk: number,
) {
  // 停車列が変われば Trip 配下すべてと一覧・概要が古くなる（UI 設計 17-3）
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ["dataset", datasetId, "trip", tripPk] }),
    queryClient.invalidateQueries({ queryKey: queryKeys.tableAll(datasetId, "trips") }),
    queryClient.invalidateQueries({ queryKey: queryKeys.tableAll(datasetId, "stop_times") }),
    queryClient.invalidateQueries({ queryKey: queryKeys.datasetSummary(datasetId) }),
  ]);
}

export function useCopyTrip(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      tripPk: number;
      version: number;
      new_trip_id?: string | null;
      copy_frequencies: boolean;
      time_shift_minutes?: number | null;
      delta_seconds?: number | null;
    }) => {
      const { tripPk, ...body } = payload;
      return api.post<TripCopyResult>(`/api/datasets/${datasetId}/trips/${tripPk}/copy`, body);
    },
    onSuccess: (_, variables) => invalidateTrip(queryClient, datasetId, variables.tripPk),
  });
}

export function useTimeShift(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      tripPk: number;
      version: number;
      delta_minutes?: number;
      delta_seconds?: number;
      include_frequencies: boolean;
      dry_run: boolean;
      /** 指定するとこの停車より後ろだけをずらす（frequencies は動かない）。 */
      after_stop_sequence?: number;
    }) => {
      const { tripPk, ...body } = payload;
      return api.post<TimeShiftResult>(
        `/api/datasets/${datasetId}/trips/${tripPk}/time-shift`,
        body,
      );
    },
    onSuccess: (result, variables) => {
      // dry_run では何も変わっていないのでキャッシュを捨てない
      if (result.applied) void invalidateTrip(queryClient, datasetId, variables.tripPk);
    },
  });
}

export interface StopTimeInput {
  stop_pk: number | null;
  arrival_time?: string | null;
  departure_time?: string | null;
  stop_headsign?: string | null;
  timepoint?: number | null;
  /**
   * **一括置換は全置換である。** ここに含めなかった列は消える（NULL になる）。
   * 一覧に出ない列（乗車・降車・走行距離）も、既存行を編集するときは
   * 読み取った値をそのまま書き戻す（`StopTimesEditor` 参照）。
   */
  pickup_type?: number | null;
  drop_off_type?: number | null;
  shape_dist_traveled?: number | null;
}

export function useReplaceStopTimes(datasetId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { tripPk: number; version: number; stop_times: StopTimeInput[] }) => {
      const { tripPk, ...body } = payload;
      return api.put<{ trip_pk: number; trip_version: number; stop_times: number }>(
        `/api/datasets/${datasetId}/trips/${tripPk}/stop-times`,
        body,
      );
    },
    onSuccess: (_, variables) => invalidateTrip(queryClient, datasetId, variables.tripPk),
  });
}

export interface UpdateStopTimeResult {
  stop_time: TableRow;
  trip_version: number;
  shifted_stop_times: number;
  delta_seconds: number;
}

/**
 * 停車 1 件の時刻を直し、必要なら後続も同じ差でずらす（単一 API・単一トランザクション）。
 *
 * **version は親の Trip のものを送る。** `stop_times` は自分の version 列を
 * 持たない（数百万行に 1 列足す判断をしていない）ため、楽観ロックは親で行う。
 * 保存成功時に親の version が 1 回だけ進む。
 */
export function useUpdateStopTime(datasetId: number, tripPk: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      stopTimePk: number;
      version: number;
      arrival_time: string | null;
      departure_time: string | null;
      shift_following?: boolean;
    }) => {
      const { stopTimePk, ...body } = payload;
      return api.patch<UpdateStopTimeResult>(
        `/api/datasets/${datasetId}/trips/${tripPk}/stop-times/${stopTimePk}`,
        body,
      );
    },
    onSuccess: () => invalidateTrip(queryClient, datasetId, tripPk),
  });
}
