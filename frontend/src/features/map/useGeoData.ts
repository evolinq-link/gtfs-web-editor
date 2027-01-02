import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { queryKeys } from "../../lib/queryKeys";

/**
 * 地図データの取得（API 設計 6-8）。
 *
 * **全件を持たない。** 表示領域（bbox）が変わるたびに取り直す。数千〜数万の
 * 停留所を一度に持つとメモリと描画の両方で破綻する（設計書 C-4）。
 *
 * `truncated` を必ず画面へ渡す。上限で打ち切られたことを隠すと
 * 「地図に無いから存在しない」と誤解される。
 */

export interface GeoFeature<G = GeoJsonGeometry> {
  type: "Feature";
  id: number;
  geometry: G | null;
  properties: Record<string, unknown>;
}

export type GeoJsonGeometry =
  | { type: "Point"; coordinates: [number, number] }
  | { type: "LineString"; coordinates: [number, number][] };

export interface FeatureCollection {
  type: "FeatureCollection";
  features: GeoFeature[];
  /** 上限で打ち切られたか。画面に警告バーを出す。 */
  truncated: boolean;
  total_in_bbox: number | null;
  /** Dataset 全体の件数（Shapes で返る）。 */
  total?: number | null;
  /** 座標が無く地図に出せない件数（Shapes で返る）。 */
  total_without_geometry?: number | null;
}

export interface Bounds {
  minLon: number;
  minLat: number;
  maxLon: number;
  maxLat: number;
}

export function boundsToParam(bounds: Bounds | null): string | undefined {
  if (!bounds) return undefined;
  // 桁を落とす。地図を数 cm 動かすたびにキャッシュキーが変わるのを防ぐ
  const round = (value: number) => Math.round(value * 10_000) / 10_000;
  return [
    round(bounds.minLon),
    round(bounds.minLat),
    round(bounds.maxLon),
    round(bounds.maxLat),
  ].join(",");
}

export interface GeoScope {
  /** この Route の停留所だけに絞る。 */
  routePk?: number | undefined;
  /** この Trip の停留所だけに絞る。 */
  tripPk?: number | undefined;
}

export function useGeoStops(
  datasetId: number,
  bounds: Bounds | null,
  scope: GeoScope,
  enabled: boolean,
) {
  const bbox = boundsToParam(bounds);
  const params = { bbox, route_pk: scope.routePk, trip_pk: scope.tripPk };

  return useQuery({
    queryKey: queryKeys.geoStops(datasetId, params),
    queryFn: ({ signal }) =>
      api.get<FeatureCollection>(`/api/datasets/${datasetId}/geo/stops`, {
        query: params,
        signal,
      }),
    enabled,
    // 移動中に空の地図を見せない
    placeholderData: keepPreviousData,
  });
}

export function useGeoShapes(datasetId: number, bounds: Bounds | null, enabled: boolean) {
  const bbox = boundsToParam(bounds);

  return useQuery({
    queryKey: ["dataset", datasetId, "geo", "shapes", { bbox }],
    queryFn: ({ signal }) =>
      api.get<FeatureCollection>(`/api/datasets/${datasetId}/geo/shapes`, {
        query: { bbox },
        signal,
      }),
    enabled,
    placeholderData: keepPreviousData,
  });
}

export interface DatasetBounds {
  bounds: {
    min_lon: number;
    min_lat: number;
    max_lon: number;
    max_lat: number;
  } | null;
}

/** Dataset 全体の外接矩形。初期表示位置に使う（全 Stops を取らないため）。 */
export function useDatasetBounds(datasetId: number) {
  return useQuery({
    queryKey: queryKeys.geoBounds(datasetId),
    queryFn: () => api.get<DatasetBounds>(`/api/datasets/${datasetId}/geo/bounds`),
    staleTime: 60_000,
  });
}

// -----------------------------------------------------------------------------
// Trip / Route を選んだときは bbox 取得をやめ、対象だけを 1 リクエストで取る
// （UI 設計 7章 / API 設計 6-8）
// -----------------------------------------------------------------------------
export interface TripMapStop {
  stop_sequence: number;
  stop_time_pk: number;
  stop: { pk: number; stop_id: string; stop_name: string | null } | null;
  raw_stop_id: string | null;
  geometry: { type: "Point"; coordinates: [number, number] } | null;
  arrival_time: string;
  departure_time: string;
  timepoint: number | null;
  stop_headsign: string | null;
}

export interface TripMap {
  trip: {
    pk: number;
    trip_id: string;
    trip_headsign: string | null;
    direction_id: number | null;
    jp_pattern_id: string | null;
    jp_trip_desc: string | null;
    route: {
      pk: number;
      route_id: string;
      route_short_name: string | null;
      route_long_name: string | null;
      route_color: string | null;
      route_text_color: string | null;
      route_type: number | null;
    } | null;
  };
  shape: {
    pk: number;
    shape_id: string;
    geometry: { type: "LineString"; coordinates: [number, number][] } | null;
    point_count: number;
    total_distance_m: number | null;
    geom_stale: boolean;
    trip_count: number;
  } | null;
  stops: TripMapStop[];
  stops_truncated: boolean;
}

export function useTripMap(datasetId: number, tripPk: number | undefined) {
  return useQuery({
    queryKey: queryKeys.tripMap(datasetId, tripPk ?? 0),
    queryFn: () => api.get<TripMap>(`/api/datasets/${datasetId}/trips/${tripPk ?? 0}/map`),
    enabled: Boolean(tripPk),
  });
}

export interface RouteMap {
  route: TripMap["trip"]["route"];
  shapes: {
    pk: number;
    shape_id: string;
    trip_count: number;
    geometry: { type: "LineString"; coordinates: [number, number][] } | null;
  }[];
  shapes_truncated: boolean;
  /** このルートに紐づく形状の総数（上限で切る前）。 */
  shapes_total?: number;
  stops: FeatureCollection;
  trip_count: number;
}

export function useRouteMap(datasetId: number, routePk: number | undefined) {
  return useQuery({
    queryKey: queryKeys.routeMap(datasetId, routePk ?? 0),
    queryFn: () => api.get<RouteMap>(`/api/datasets/${datasetId}/routes/${routePk ?? 0}/map`),
    enabled: Boolean(routePk),
  });
}
