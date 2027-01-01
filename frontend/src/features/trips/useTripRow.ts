import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { TableRow } from "../../api/types";

/**
 * 便の 1 行を取る（`version` が必要な操作のため）。
 *
 * `trips/{pk}/map` は地図用の集約で `version` を含まない（API 設計 6-8）。
 * 複製・時刻シフトは楽観ロックのため `version` を必須とするので、単行取得で
 * 現在値を引く。**`version` を持たないまま更新を投げる経路を作らない。**
 */
export function useTripRow(datasetId: number, tripPk: number) {
  const query = useQuery({
    queryKey: ["dataset", datasetId, "table", "trips", "row", tripPk],
    queryFn: () => api.get<TableRow>(`/api/datasets/${datasetId}/trips/${tripPk}`),
    enabled: Number.isFinite(tripPk),
  });

  const version = typeof query.data?.version === "number" ? query.data.version : null;
  return { row: query.data ?? null, version, loading: query.isPending };
}
