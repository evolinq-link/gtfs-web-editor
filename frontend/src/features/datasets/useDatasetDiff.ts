import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";

/**
 * 改正差分（Dataset 同士の比較）のデータ取得。
 *
 * `backend/app/services/dataset_diff_service.py` が自然キー（route_id /
 * stop_id / trip_id）で突き合わせた結果をそのまま描画する。
 */

export interface FieldChange {
  field: string;
  before: unknown;
  after: unknown;
}

export interface RowDiff {
  key: string;
  label: string | null;
  changes: FieldChange[];
}

export interface TableDiff {
  table: "routes" | "stops" | "services" | "trips";
  added: RowDiff[];
  removed: RowDiff[];
  changed: RowDiff[];
  unchanged_count: number;
  truncated: boolean;
}

export interface DatasetComparison {
  base_dataset_id: number;
  target_dataset_id: number;
  tables: TableDiff[];
}

export function useDatasetComparison(
  datasetId: number,
  otherDatasetId: number | null,
) {
  return useQuery({
    queryKey: ["dataset", datasetId, "compare", otherDatasetId],
    queryFn: () =>
      api.get<DatasetComparison>(
        `/api/datasets/${datasetId}/compare/${otherDatasetId}`,
      ),
    enabled: otherDatasetId !== null,
  });
}

export interface StopTimeRow {
  stop_sequence: number;
  stop_id: string | null;
  stop_name: string | null;
  arrival_time: string;
  departure_time: string;
}

export interface TripStopTimesDiff {
  trip_id: string;
  base: StopTimeRow[];
  target: StopTimeRow[];
}

export function useTripStopTimesDiff(
  datasetId: number,
  otherDatasetId: number | null,
  tripId: string | null,
) {
  return useQuery({
    queryKey: [
      "dataset",
      datasetId,
      "compare",
      otherDatasetId,
      "trips",
      tripId,
    ],
    queryFn: () =>
      api.get<TripStopTimesDiff>(
        `/api/datasets/${datasetId}/compare/${otherDatasetId}/trips/${tripId}`,
      ),
    enabled: otherDatasetId !== null && tripId !== null,
  });
}
