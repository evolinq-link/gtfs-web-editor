import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { Page } from "../../api/types";
import { queryKeys } from "../../lib/queryKeys";
import type { Bounds } from "../map/useGeoData";
import { boundsToParam } from "../map/useGeoData";
import type { GisLayerType } from "./gisLayerTypes";

/**
 * GIS分析レイヤ(Basicプラン向け)の API 呼び出し。
 *
 * 3 つの異なる関心事をまとめている(責務はバックエンドと同じ形で分かれている):
 *   - 全国共通データの取り込み(管理者専用)
 *   - Project 単位の表示設定
 *   - 地図への配信(bbox 駆動)
 */

// -----------------------------------------------------------------------------
// 管理者向け: 取り込み
// -----------------------------------------------------------------------------
export type GisImportBatchStatus = "processing" | "completed" | "failed";
export type GisImportBatchSource = "upload" | "api";

export interface GisImportBatch {
  id: number;
  layer_type: GisLayerType;
  prefecture_code: string;
  source: GisImportBatchSource;
  source_filename: string;
  status: GisImportBatchStatus;
  row_count: number;
  error_message: string | null;
  created_at: string;
  created_by: number | null;
}

const IMPORTS_KEY = ["gis-layers", "imports"] as const;

export function useGisImportBatches(page: number) {
  return useQuery({
    queryKey: [...IMPORTS_KEY, "list", page] as const,
    queryFn: () =>
      api.get<Page<GisImportBatch>>("/api/gis-layers/imports", {
        query: { page, page_size: 50 },
      }),
    placeholderData: keepPreviousData,
  });
}

export interface GisImportAccepted {
  job_id: number;
  type: string;
  status: string;
}

export function useCreateGisImport() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      layerType: GisLayerType;
      prefectureCode: string;
      file: File;
    }) => {
      const form = new FormData();
      form.append("layer_type", payload.layerType);
      form.append("prefecture_code", payload.prefectureCode);
      form.append("file", payload.file);
      return api.post<GisImportAccepted>("/api/gis-layers/imports/upload", form);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: IMPORTS_KEY });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

/**
 * 不動産情報ライブラリからの自動取得(APIキーが必要 / `useReinfolibStatus` で判定)。
 *
 * 都道府県コードを渡すだけでよい。学校・医療機関・地価公示・地価調査・
 * 人口メッシュ(将来推計)・駅別乗降客数の6種別に対応する(標高・傾斜度
 * メッシュは対応する一括取得手段が無いため非対応)。
 */
export function useFetchGisImport() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      layerType: GisLayerType;
      prefectureCode: string;
      year?: number;
    }) =>
      api.post<GisImportAccepted>("/api/gis-layers/imports/fetch", {
        layer_type: payload.layerType,
        prefecture_code: payload.prefectureCode,
        year: payload.year ?? null,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: IMPORTS_KEY });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

/** APIキーが設定されているか。未設定の間は自動取得を無効表示にする。 */
export function useReinfolibStatus() {
  return useQuery({
    queryKey: ["gis-layers", "reinfolib-status"] as const,
    queryFn: () => api.get<{ configured: boolean }>("/api/gis-layers/reinfolib-status"),
    staleTime: 60_000,
  });
}

export function useDeleteGisImport() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (batchId: number) => api.delete<void>(`/api/gis-layers/imports/${batchId}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: IMPORTS_KEY });
    },
  });
}

// -----------------------------------------------------------------------------
// Project 単位の表示設定
// -----------------------------------------------------------------------------
export interface GisLayerBBox {
  min_lon: number;
  min_lat: number;
  max_lon: number;
  max_lat: number;
}

export interface ProjectGisLayer {
  layer_type: GisLayerType;
  enabled: boolean;
  prefecture_codes: string[];
  bbox: GisLayerBBox | null;
  updated_at: string | null;
}

function projectGisLayersKey(projectId: number) {
  return ["project", projectId, "gis-layers"] as const;
}

export function useProjectGisLayers(projectId: number) {
  return useQuery({
    queryKey: projectGisLayersKey(projectId),
    queryFn: () =>
      api.get<ProjectGisLayer[]>(`/api/projects/${projectId}/gis-layers`),
    enabled: Number.isFinite(projectId),
  });
}

export function useUpdateProjectGisLayer(projectId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      layerType: GisLayerType;
      enabled: boolean;
      prefectureCodes: string[];
      bbox: GisLayerBBox | null;
    }) =>
      api.put<ProjectGisLayer>(
        `/api/projects/${projectId}/gis-layers/${payload.layerType}`,
        {
          enabled: payload.enabled,
          prefecture_codes: payload.prefectureCodes,
          bbox: payload.bbox,
        },
      ),
    onSuccess: (saved) => {
      queryClient.setQueryData<ProjectGisLayer[]>(
        projectGisLayersKey(projectId),
        (previous) =>
          (previous ?? []).map((item) =>
            item.layer_type === saved.layer_type ? saved : item,
          ),
      );
    },
  });
}

// -----------------------------------------------------------------------------
// 地図への配信(bbox 駆動)
// -----------------------------------------------------------------------------
export type GisGeoJsonGeometry =
  | { type: "Point"; coordinates: [number, number] }
  | { type: "Polygon"; coordinates: [number, number][][] }
  | { type: "MultiPolygon"; coordinates: [number, number][][][] };

export interface GisFeature {
  type: "Feature";
  id: number;
  geometry: GisGeoJsonGeometry | null;
  properties: Record<string, unknown> & { prefecture_code: string };
}

export interface GisFeatureCollection {
  type: "FeatureCollection";
  features: GisFeature[];
  truncated: boolean;
  total_in_bbox: number | null;
}

/** 有効化されているレイヤだけ叩く(呼び出し側が `enabled` を渡す)。 */
export function useGisLayerFeatures(
  datasetId: number,
  layerType: GisLayerType,
  bounds: Bounds | null,
  enabled: boolean,
) {
  const bbox = boundsToParam(bounds);
  const params = { bbox };

  return useQuery({
    queryKey: queryKeys.gisLayerFeatures(datasetId, layerType, params),
    queryFn: () =>
      api.get<GisFeatureCollection>(
        `/api/datasets/${datasetId}/gis-layers/${layerType}/features`,
        { query: params },
      ),
    enabled,
    placeholderData: keepPreviousData,
    // 有効化されていないレイヤ(404)を何度も再試行しない
    retry: false,
  });
}

/**
 * 7種別ぶんをまとめて呼ぶ。
 *
 * **ループの中で `useGisLayerFeatures` を呼ばない。** 種別数は固定
 * （`GIS_LAYER_TYPES`）なので実害は無いが、React Hooks のルール検査
 * （呼び出し順序が静的であること）を素直に満たすため、7 回を展開して書く。
 */
export function useAllGisLayerFeatures(
  datasetId: number,
  bounds: Bounds | null,
  enabledMap: Record<GisLayerType, boolean>,
): Record<GisLayerType, ReturnType<typeof useGisLayerFeatures>> {
  return {
    population_mesh: useGisLayerFeatures(
      datasetId,
      "population_mesh",
      bounds,
      enabledMap.population_mesh,
    ),
    school: useGisLayerFeatures(datasetId, "school", bounds, enabledMap.school),
    medical_facility: useGisLayerFeatures(
      datasetId,
      "medical_facility",
      bounds,
      enabledMap.medical_facility,
    ),
    land_price_public: useGisLayerFeatures(
      datasetId,
      "land_price_public",
      bounds,
      enabledMap.land_price_public,
    ),
    land_price_prefectural: useGisLayerFeatures(
      datasetId,
      "land_price_prefectural",
      bounds,
      enabledMap.land_price_prefectural,
    ),
    elevation_slope_mesh: useGisLayerFeatures(
      datasetId,
      "elevation_slope_mesh",
      bounds,
      enabledMap.elevation_slope_mesh,
    ),
    station_ridership: useGisLayerFeatures(
      datasetId,
      "station_ridership",
      bounds,
      enabledMap.station_ridership,
    ),
  };
}
