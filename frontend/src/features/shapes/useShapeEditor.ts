import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { TableListResponse, TableRow } from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";
import type { DraftPoint } from "./shapeDraft";

/**
 * Shape 編集の API 呼び出し（API 設計 6-6 / 7章）。
 *
 * **経路探索と保存を別のフックに分けている。** 経路探索は Preview を返す
 * だけで DB を変えない（要件22）。保存は `PUT /points` だけが行う。
 * 混ぜると「探索したら保存されていた」という事故につながる。
 */

// -----------------------------------------------------------------------------
// 読み取り
// -----------------------------------------------------------------------------
export interface ShapeSummary {
  pk: number;
  shape_id: string;
  point_count: number | null;
  total_distance_m: number | null;
  dist_unit: string | null;
  version: number;
}

export interface ShapeUsage {
  shape: ShapeSummary;
  trip_count: number;
  /** 複数の便が共有しているか。**保存方法の既定を変える判断に使う。** */
  shared: boolean;
  trips: { pk: number; trip_id: string; trip_headsign: string | null }[];
  trips_truncated: boolean;
}

export function useShapeUsage(datasetId: number, shapePk: number) {
  return useQuery({
    queryKey: ["dataset", datasetId, "shape", shapePk, "usage"],
    queryFn: () => api.get<ShapeUsage>(`/api/datasets/${datasetId}/shapes/${shapePk}/usage`),
  });
}

/** 1 リクエストの上限（サーバの MAX_PAGE_SIZE）。 */
const POINTS_PAGE_SIZE = 200;
/**
 * 追いかけるページ数の上限。
 *
 * 200 × 100 = 20,000 点で、これは保存側の上限（`MAX_POINTS`）と同じである。
 * ここに当たる形状はそもそも保存できないため、上限を揃えておけば
 * 「読めたのに保存できない」も「保存できるのに読めない」も起きない。
 */
const POINTS_MAX_PAGES = 100;

export interface ShapePointsResult {
  points: DraftPoint[];
  /**
   * 上限で打ち切ったか。
   *
   * **打ち切ったら保存させてはいけない。** 保存は点列の全置換なので、
   * 読めなかった末尾を黙って捨ててしまう。
   */
  truncated: boolean;
}

/**
 * 点列。編集の初期値になる。
 *
 * ここだけは全件が要る（**線の一部だけ編集させると形が壊れる**）。
 * 点列はキーセットページングなので、カーソルを追って繋ぐ。
 */
export function useShapePoints(datasetId: number, shapePk: number) {
  return useQuery({
    queryKey: queryKeys.shapePoints(datasetId, shapePk),
    queryFn: async (): Promise<ShapePointsResult> => {
      const rows: TableRow[] = [];
      let cursor: number | null = null;

      for (let page = 0; page < POINTS_MAX_PAGES; page += 1) {
        const response: TableListResponse = await api.get<TableListResponse>(
          `/api/datasets/${datasetId}/shapes/${shapePk}/points`,
          { query: { page_size: POINTS_PAGE_SIZE, after: cursor } },
        );
        rows.push(...response.items);
        if (!response.has_more || response.next_cursor === null) {
          return { points: pointsFromRows(rows), truncated: false };
        }
        cursor = response.next_cursor;
      }

      return { points: pointsFromRows(rows), truncated: true };
    },
  });
}

export function pointsFromRows(rows: TableRow[]): DraftPoint[] {
  return rows
    .map((row) => ({
      lat: typeof row["shape_pt_lat"] === "number" ? row["shape_pt_lat"] : NaN,
      lon: typeof row["shape_pt_lon"] === "number" ? row["shape_pt_lon"] : NaN,
      dist: typeof row["shape_dist_traveled"] === "number" ? row["shape_dist_traveled"] : null,
    }))
    .filter((point) => Number.isFinite(point.lat) && Number.isFinite(point.lon));
}

// -----------------------------------------------------------------------------
// 経路探索（Preview のみ / 要件22）
// -----------------------------------------------------------------------------
export interface RoutingCapabilities {
  engine: string;
  configured: boolean;
  costings: { value: string; label: string }[];
  default_costing: string | null;
  supports_map_matching: boolean;
  supports_exclusions: boolean;
  max_waypoints: number;
  reason: string | null;
}

export function useRoutingCapabilities() {
  return useQuery({
    queryKey: ["routing", "capabilities"],
    queryFn: () => api.get<RoutingCapabilities>("/api/routing/capabilities"),
    // エンジンの起動状態は変わりうるが、画面を開くたびに何度も叩く必要はない
    staleTime: 60_000,
    // 未構成でも画面は動く。失敗しても再試行を繰り返さない
    retry: false,
  });
}

export interface RouteResult {
  geometry: { type: "LineString"; coordinates: [number, number][] } | null;
  distance_m: number;
  duration_s: number;
  point_count: number;
  engine: { name: string; costing: string };
  warnings: { code?: string; message?: string }[];
  simplification: {
    input_points: number;
    output_points: number;
    tolerance_m: number;
  } | null;
  waypoints_used?: {
    stop_sequence: number;
    stop_pk: number;
    stop_name: string | null;
  }[];
}

/**
 * 経由地から経路を引く。**DB は変わらない。**
 *
 * Dataset スコープ(`/api/datasets/{datasetId}/routing/route`)。
 */
export function useRoutePreview(datasetId: number) {
  return useMutation({
    mutationFn: (payload: {
      waypoints: { lat: number; lon: number }[];
      costing: string;
      simplify_tolerance_m: number | null;
    }) => api.post<RouteResult>(`/api/datasets/${datasetId}/routing/route`, payload),
  });
}

/** 下書きの点列を道路へ吸着させる（マップマッチング）。 */
export function useMapMatch(datasetId: number) {
  return useMutation({
    mutationFn: (payload: {
      points: { lat: number; lon: number }[];
      costing: string;
      simplify_tolerance_m: number | null;
    }) => api.post<RouteResult>(`/api/datasets/${datasetId}/routing/match`, payload),
  });
}

/**
 * Trip の停留所列から候補を生成する。
 *
 * `mode: "straight_line"`（既定）はエンジン不要で常に使える（停留所を
 * 直線で結ぶだけ）。`mode: "route"` は経路探索エンジンでの生成（要設定）。
 */
export function useShapeCandidate(datasetId: number) {
  return useMutation({
    mutationFn: (payload: {
      tripPk: number;
      mode?: "route" | "straight_line";
      costing: string;
      simplify_tolerance_m: number | null;
    }) =>
      api.post<RouteResult>(`/api/datasets/${datasetId}/trips/${payload.tripPk}/shape-candidate`, {
        mode: payload.mode ?? "straight_line",
        costing: payload.costing,
        simplify_tolerance_m: payload.simplify_tolerance_m,
      }),
  });
}

// -----------------------------------------------------------------------------
// 保存（ここだけが DB を変える）
// -----------------------------------------------------------------------------
export interface ReplacePointsResult {
  shape: ShapeSummary;
  mode: "new_shape" | "overwrite";
  created_shape: boolean;
  id_generation: { rule: string };
  replaced_points: number;
  applied_to_trip_pk: number | null;
  /** 影響した便の数。**上書き時にこれを必ず見せる。** */
  affected_trips: number;
  recalculated_dist: RecalcResult | null;
}

export function useReplaceShapePoints(datasetId: number, shapePk: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      version: number;
      points: DraftPoint[];
      mode: "new_shape" | "overwrite";
      new_shape_id: string | null;
      apply_to_trip_pk: number | null;
      recalc_dist: boolean;
    }) =>
      api.put<ReplacePointsResult>(`/api/datasets/${datasetId}/shapes/${shapePk}/points`, {
        version: payload.version,
        mode: payload.mode,
        new_shape_id: payload.new_shape_id,
        apply_to_trip_pk: payload.apply_to_trip_pk,
        recalc_dist: payload.recalc_dist,
        points: payload.points.map((point) => ({
          shape_pt_lat: point.lat,
          shape_pt_lon: point.lon,
        })),
      }),
    onSuccess: () => invalidateShape(queryClient, datasetId, shapePk),
  });
}

export interface RecalcResult {
  dry_run: boolean;
  /** 算出方法。**画面に必ず出す**（要件23 が算出方法の明確化を求めている）。 */
  algorithm: string;
  unit: string;
  affected_rows: number;
  preview: {
    shape_pt_sequence: number;
    before: number | null;
    after: number;
  }[];
  preview_truncated: boolean;
  warnings: { code?: string; message?: string }[];
  applied?: boolean;
  shape_version?: number;
}

export function useRecalcShapeDist(datasetId: number, shapePk: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { version: number | null; dry_run: boolean }) =>
      api.post<RecalcResult>(`/api/datasets/${datasetId}/shapes/${shapePk}/recalc-dist`, payload),
    onSuccess: (result) => {
      // dry_run では何も変わらないので無効化しない（無駄な再取得を避ける）
      if (!result.dry_run) invalidateShape(queryClient, datasetId, shapePk);
    },
  });
}

/**
 * 無効化するもの（UI 設計 17-3）。
 *
 * 形状を保存すると `shapes` の集計・点列・地図・便の割り当てが同時に変わる。
 * どれか 1 つ忘れると「保存したのに地図が古い」になるため、まとめて捨てる。
 */
function invalidateShape(
  queryClient: ReturnType<typeof useQueryClient>,
  datasetId: number,
  shapePk: number,
): void {
  void queryClient.invalidateQueries({
    queryKey: queryKeys.shapePoints(datasetId, shapePk),
  });
  void queryClient.invalidateQueries({
    queryKey: ["dataset", datasetId, "shape", shapePk, "usage"],
  });
  void queryClient.invalidateQueries({
    queryKey: queryKeys.tableAll(datasetId, "shapes"),
  });
  void queryClient.invalidateQueries({
    queryKey: queryKeys.tableAll(datasetId, "trips"),
  });
  // どの便の地図が変わったかは new_shape の対象しか分からないため、
  // Trip 配下はまとめて捨てる（数が少なく、費用も小さい）
  void queryClient.invalidateQueries({
    queryKey: ["dataset", datasetId, "trip"],
  });
  void queryClient.invalidateQueries({
    queryKey: ["dataset", datasetId, "geo"],
  });
  void queryClient.invalidateQueries({
    queryKey: queryKeys.datasetSummary(datasetId),
  });
}
