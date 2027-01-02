import "leaflet/dist/leaflet.css";
import "leaflet.markercluster/dist/MarkerCluster.css";
import "leaflet.markercluster/dist/MarkerCluster.Default.css";

import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { LeafletMap, useMap } from "../../lib/leafletMap";

import { FilterableSelect } from "../../components/FilterableSelect";
import { Icon } from "../../components/Icon";
import { QueryError } from "../../components/QueryError";
import { Skeleton } from "../../components/Skeleton";
import { useDatasetSummary } from "../datasets/useDatasets";
import { useAllTableRows, useTableRows } from "../tables/useTableData";
import {
  GIS_LAYER_COLORS,
  GIS_LAYER_GEOMETRY_KIND,
  GIS_LAYER_LABELS,
  GIS_LAYER_TYPES,
  POPULATION_MESH_INDICATORS,
  discoverPopulationMeshYears,
  discoverSchoolCategories,
  schoolCategoryLabel,
} from "../gis-layers/gisLayerTypes";
import type { GisLayerType } from "../gis-layers/gisLayerTypes";
import { useAllGisLayerFeatures, useProjectGisLayers } from "../gis-layers/useGisLayers";
import type { GisFeature } from "../gis-layers/useGisLayers";
import { GisPointLayer } from "./GisPointLayer";
import { GisPolygonLayer } from "./GisPolygonLayer";
import { GisPolygonLegend } from "./GisPolygonLegend";
import { CLUSTER_MAX_ZOOM, JAPAN_CENTER, JAPAN_ZOOM } from "./mapConfig";
import { MapBoundsWatcher } from "./MapBoundsWatcher";
import { MapTileLayer, TileErrorNotice } from "./MapTileLayer";
import { describeDatasetShapes, describeRouteShapes } from "./shapeVisibility";
import { useTileLoadState } from "./useTileLoadState";
import { featuresToPoints, tripStopsToPoints } from "./mapPoints";
import type { StopPoint } from "./mapPoints";
import { FocusedStopLayer, ShapesLayer, StopsLayer } from "./StopsLayer";
import { useDatasetBounds, useGeoShapes, useGeoStops, useRouteMap, useTripMap } from "./useGeoData";
import type { Bounds } from "./useGeoData";

/** チェックボックスの既定値(すべて非表示)。GIS_LAYER_TYPES は固定長。 */
function emptyGisLayerState(): Record<GisLayerType, boolean> {
  return Object.fromEntries(GIS_LAYER_TYPES.map((type) => [type, false])) as Record<
    GisLayerType,
    boolean
  >;
}

/**
 * S-06 Map（UI 設計 7章）。
 *
 * 設計上の要点は 3 つある。
 *
 *   1. **全件を持たない。** 表示領域（bbox）が変わったら取り直す
 *   2. **打ち切りを隠さない。** 上限に当たったら地図下に警告バーを出す
 *   3. **座標が無い停留所を地図の外に出す。** 地図しか見ないと
 *      「存在しない」と誤解されるため、件数を必ず可視化する
 *
 * Route / Trip を選んだときは bbox 取得をやめ、対象だけを 1 リクエストで
 * 取って描く（API 設計 6-8）。
 */

/**
 * 初期表示位置を決める。
 *
 * 優先順は「表からの地図ジャンプ（focus）」→「Dataset の外接矩形」。
 * 1 度だけ適用する。以降は利用者の操作を上書きしない。
 */
function InitialView({
  bounds,
  focus,
}: {
  bounds: Bounds | null;
  focus: { lat: number; lon: number } | null;
}) {
  const map = useMap();
  const applied = useRef(false);

  useEffect(() => {
    if (applied.current) return;

    if (focus) {
      applied.current = true;
      map.setView([focus.lat, focus.lon], 16);
      return;
    }

    if (!bounds) return;
    applied.current = true;
    map.fitBounds(
      [
        [bounds.minLat, bounds.minLon],
        [bounds.maxLat, bounds.maxLon],
      ],
      { padding: [24, 24] },
    );
  }, [bounds, focus, map]);

  return null;
}

/** 表示用の文字列。列の値は JSON なので実行時の型で判断する。 */
function asText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number") return String(value);
  return "";
}

interface Option {
  pk: number;
  label: string;
}

/** Route の選択肢。件数の上限を設けず、全件を取ってから選ばせる。 */
function useRouteOptions(datasetId: number): Option[] {
  const query = useAllTableRows(datasetId, "routes", "routes", { sort: "route_id" });
  return useMemo(
    () =>
      (query.data ?? []).map((row) => ({
        pk: row.pk,
        label:
          [row["route_short_name"], row["route_long_name"]]
            .filter((value): value is string => typeof value === "string" && value !== "")
            .join(" ") ||
          asText(row["route_id"]) ||
          `#${row.pk}`,
      })),
    [query.data],
  );
}

function useTripOptions(datasetId: number, routePk: number | undefined): Option[] {
  const query = useAllTableRows(
    datasetId,
    "trips",
    "trips",
    {
      sort: "trip_id",
      filters: routePk
        ? [{ column: "route_id_pk", op: "eq", value: String(routePk) }]
        : undefined,
    },
    Boolean(routePk),
  );

  return useMemo(
    () =>
      (query.data ?? []).map((row) => ({
        pk: row.pk,
        label: [row["trip_id"], row["trip_headsign"]]
          .filter((value): value is string => typeof value === "string" && value !== "")
          .join(" / "),
      })),
    [query.data],
  );
}

export function MapPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const [searchParams, setSearchParams] = useSearchParams();

  const routePk = searchParams.get("route_pk") ? Number(searchParams.get("route_pk")) : undefined;
  const tripPk = searchParams.get("trip_pk") ? Number(searchParams.get("trip_pk")) : undefined;

  // 表から「🗺」で飛んできたとき、その座標へ寄せる（UI 設計 6-1）。
  // URL には内部 pk ではなく利用者が読める GTFS の stop_id を載せる。
  const focusStopIdParam = searchParams.get("focus_stop_id")?.trim() ?? "";
  const focusStopId = focusStopIdParam === "" ? null : focusStopIdParam;
  const focusedStopQuery = useTableRows(
    datasetId,
    "stops",
    "stops",
    {
      pageSize: 1,
      filters: focusStopId
        ? [{ column: "stop_id", op: "eq", value: focusStopId }]
        : undefined,
    },
    focusStopId !== null,
  );
  const focusedStop = useMemo<StopPoint | null>(() => {
    const row = focusedStopQuery.data?.items[0];
    if (!row || typeof row.stop_lat !== "number" || typeof row.stop_lon !== "number") return null;
    return {
      pk: row.pk,
      lat: row.stop_lat,
      lon: row.stop_lon,
      stopId: asText(row.stop_id),
      stopName: asText(row.stop_name),
      locationType: typeof row.location_type === "number" ? row.location_type : null,
    };
  }, [focusedStopQuery.data]);
  const focusLat = Number(searchParams.get("focus_lat"));
  const focusLon = Number(searchParams.get("focus_lon"));
  const focus =
    searchParams.has("focus_lat") && searchParams.has("focus_lon") &&
    Number.isFinite(focusLat) && Number.isFinite(focusLon) && Math.abs(focusLat) <= 90 && Math.abs(focusLon) <= 180
      ? { lat: focusLat, lon: focusLon }
      : null;

  const [showStops, setShowStops] = useState(true);
  const [showShapes, setShowShapes] = useState(true);
  const tileState = useTileLoadState();
  const [gisLayersChecked, setGisLayersChecked] = useState<Record<GisLayerType, boolean>>(
    emptyGisLayerState,
  );
  const [gisSectionOpen, setGisSectionOpen] = useState(true);
  // 人口メッシュの指標(総数/年少人口 等)と年。年は実データから検出するため
  // 既定値は無し(読み込めた時点で最も古い年を選ぶ)
  const [populationMeshIndicator, setPopulationMeshIndicator] = useState(
    POPULATION_MESH_INDICATORS[0]?.property ?? "PTN",
  );
  const [populationMeshYear, setPopulationMeshYear] = useState<string | null>(null);
  // 学校: 種別(小学校・中学校 等)ごとのON/OFF。除外リスト方式にして、
  // 種別が新しく見つかったときは既定で表示(除外リストに無い)にする
  const [schoolCategoriesExcluded, setSchoolCategoriesExcluded] = useState<Set<string>>(
    () => new Set(),
  );
  const [bounds, setBounds] = useState<Bounds | null>(null);
  const [zoom, setZoom] = useState(JAPAN_ZOOM);

  const summary = useDatasetSummary(datasetId);
  const datasetBounds = useDatasetBounds(datasetId);
  // Trip / Route を選んでいる間は bbox 取得をやめる（UI 設計 7章）
  const scoped = Boolean(tripPk ?? routePk);
  // GIS分析データ(Basicプラン向け)。free では機能自体が無い(役割とは独立の軸)
  const gisAnalysisAllowed = summary.data?.dataset.plan_features.gis_analysis ?? false;
  const projectId = summary.data?.dataset.project?.id;
  const projectGisLayers = useProjectGisLayers(projectId ?? Number.NaN);
  // Project で有効化されている種別だけを候補に出す(実データが無い種別を
  // チェックボックスに並べても、選んでも何も表示されない)
  const availableGisLayerTypes = (projectGisLayers.data ?? [])
    .filter((layer) => layer.enabled)
    .map((layer) => layer.layer_type);
  const gisLayerEnabledMap = Object.fromEntries(
    GIS_LAYER_TYPES.map((type) => [
      type,
      gisAnalysisAllowed &&
        !scoped &&
        availableGisLayerTypes.includes(type) &&
        gisLayersChecked[type],
    ]),
  ) as Record<GisLayerType, boolean>;
  const gisLayerFeatures = useAllGisLayerFeatures(datasetId, bounds, gisLayerEnabledMap);

  // 人口メッシュ: 選んだ指標で実際に存在する年を検出し、指標を切り替えた
  // 直後や初回読み込み時は最も古い年(≒現在に近い年)を既定にする
  const populationMeshYears = discoverPopulationMeshYears(
    gisLayerFeatures.population_mesh.data?.features ?? [],
    populationMeshIndicator,
  );
  useEffect(() => {
    if (populationMeshYears.length === 0) return;
    if (populationMeshYear !== null && populationMeshYears.includes(populationMeshYear)) return;
    setPopulationMeshYear(populationMeshYears[0] ?? null);
  }, [populationMeshYears, populationMeshYear]);
  const populationMeshColorProperty = populationMeshYear
    ? `${populationMeshIndicator}_${populationMeshYear}`
    : undefined;

  // 学校: 分類名(小学校・中学校 等)だけを候補にする。取得元によって
  // 列が違う(不動産情報ライブラリはP29_003_name_ja、Shapefileアップロード
  // はP29_003=コード)ため、`schoolCategoryLabel` がどちらでも読み替える
  const schoolFeatures = useMemo(
    () => gisLayerFeatures.school.data?.features ?? [],
    [gisLayerFeatures.school.data],
  );
  const schoolCategories = useMemo(
    () => discoverSchoolCategories(schoolFeatures),
    [schoolFeatures],
  );
  const schoolFeaturesFiltered: GisFeature[] = useMemo(
    () =>
      schoolCategories.length === 0
        ? schoolFeatures
        : schoolFeatures.filter((feature) => {
            const label = schoolCategoryLabel(feature.properties);
            return label === null || !schoolCategoriesExcluded.has(label);
          }),
    [schoolFeatures, schoolCategories, schoolCategoriesExcluded],
  );

  const stopsQuery = useGeoStops(datasetId, bounds, {}, showStops && !scoped);
  const shapesQuery = useGeoShapes(datasetId, bounds, showShapes && !scoped);
  const tripMap = useTripMap(datasetId, tripPk);
  const routeMap = useRouteMap(datasetId, routePk && !tripPk ? routePk : undefined);
  // 選んだ便・路線に停車が無い（作成直後など）ときは、地図を空にせず
  // Dataset の登録済み停留所を表示する。
  const scopedStopsEmpty =
    scoped &&
    (tripPk
      ? tripMap.data !== undefined && tripMap.data.stops.length === 0
      : routeMap.data !== undefined && routeMap.data.stops.features.length === 0);
  const fallbackStopsQuery = useGeoStops(
    datasetId,
    bounds,
    {},
    showStops && scopedStopsEmpty,
  );

  const routeOptions = useRouteOptions(datasetId);
  const tripOptions = useTripOptions(datasetId, routePk);

  // 座標が無い停留所（地図に出せない）。件数を必ず見せる
  const missingCoords = useTableRows(datasetId, "stops", "stops", {
    pageSize: 1,
    filters: [{ column: "stop_lat", op: "isnull", value: "true" }],
  });

  const initialBounds = datasetBounds.data?.bounds
    ? {
        minLon: datasetBounds.data.bounds.min_lon,
        minLat: datasetBounds.data.bounds.min_lat,
        maxLon: datasetBounds.data.bounds.max_lon,
        maxLat: datasetBounds.data.bounds.max_lat,
      }
    : null;

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    setSearchParams(next, { replace: true });
  };

  // --- 描画するもの -------------------------------------------------------
  // **参照を安定させる。** レイヤは `points` の同一性で作り直すため、
  // 毎レンダーで新しい配列を渡すと数千点のマーカーを作り直してしまう
  const { stopPoints, showSequence } = useMemo<{
    stopPoints: StopPoint[];
    showSequence: boolean;
  }>(() => {
    if (tripPk && tripMap.data) {
      const tripPoints = tripStopsToPoints(tripMap.data.stops);
      if (tripPoints.length === 0 && showStops && fallbackStopsQuery.data) {
        return {
          stopPoints: featuresToPoints(fallbackStopsQuery.data.features),
          showSequence: false,
        };
      }
      // Trip 表示のときだけ停車順のラベルを出す
      return { stopPoints: tripPoints, showSequence: true };
    }
    if (routePk && routeMap.data) {
      const routePoints = featuresToPoints(routeMap.data.stops.features);
      if (routePoints.length === 0 && showStops && fallbackStopsQuery.data) {
        return {
          stopPoints: featuresToPoints(fallbackStopsQuery.data.features),
          showSequence: false,
        };
      }
      return { stopPoints: routePoints, showSequence: false };
    }
    if (showStops && stopsQuery.data) {
      return { stopPoints: featuresToPoints(stopsQuery.data.features), showSequence: false };
    }
    return { stopPoints: [], showSequence: false };
  }, [
    tripPk,
    tripMap.data,
    routePk,
    routeMap.data,
    showStops,
    stopsQuery.data,
    fallbackStopsQuery.data,
  ]);

  const lines = useMemo(() => {
    if (tripPk && tripMap.data?.shape?.geometry) {
      const shape = tripMap.data.shape;
      return [
        {
          pk: shape.pk,
          label: `${shape.shape_id}（${shape.point_count} 点）`,
          coordinates: shape.geometry?.coordinates ?? [],
          color: tripMap.data.trip.route?.route_color ?? null,
        },
      ];
    }
    if (routePk && routeMap.data) {
      return routeMap.data.shapes
        .filter((shape) => shape.geometry)
        .map((shape) => ({
          pk: shape.pk,
          label: `${shape.shape_id}（${shape.trip_count} 便）`,
          coordinates: shape.geometry?.coordinates ?? [],
          color: routeMap.data?.route?.route_color ?? null,
        }));
    }
    if (showShapes && shapesQuery.data) {
      return shapesQuery.data.features
        .filter((feature) => feature.geometry?.type === "LineString")
        .map((feature) => ({
          pk: feature.id,
          label: asText(feature.properties["shape_id"]) || `#${feature.id}`,
          coordinates: feature.geometry?.type === "LineString" ? feature.geometry.coordinates : [],
          color: null,
        }));
    }
    return [];
  }, [tripPk, tripMap.data, routePk, routeMap.data, showShapes, shapesQuery.data]);

  // **打ち切りの理由を層ごとに分ける。** 「制限しています」だけでは
  // 何がどれだけ隠れているのか分からない。
  const truncationReasons: string[] = [];
  if (!scoped && stopsQuery.data?.truncated) {
    const total = stopsQuery.data.total_in_bbox;
    truncationReasons.push(
      `停留所${total !== null ? `（表示範囲内 ${total.toLocaleString()} 件）` : ""}`,
    );
  }
  if (scopedStopsEmpty && fallbackStopsQuery.data?.truncated) {
    const total = fallbackStopsQuery.data.total_in_bbox;
    truncationReasons.push(
      `停留所${total !== null ? `（表示範囲内 ${total.toLocaleString()} 件）` : ""}`,
    );
  }
  if (!scoped && showShapes && shapesQuery.data?.truncated) {
    const total = shapesQuery.data.total_in_bbox;
    truncationReasons.push(
      `形状${total !== null ? `（表示範囲内 ${total.toLocaleString()} 本）` : ""}`,
    );
  }
  if (tripMap.data?.stops_truncated) truncationReasons.push("便の停留所");
  if (routeMap.data?.shapes_truncated) truncationReasons.push("路線の形状");
  for (const layerType of availableGisLayerTypes) {
    if (gisLayersChecked[layerType] && gisLayerFeatures[layerType].data?.truncated) {
      truncationReasons.push(GIS_LAYER_LABELS[layerType]);
    }
  }
  const truncated = truncationReasons.length > 0;
  const missingCount = missingCoords.data?.total ?? 0;

  // 形状の総数・表示数・非表示理由を 1 行にまとめる
  const shapeSummaryText = scoped
    ? tripPk
      ? tripMap.data
        ? tripMap.data.shape
          ? `形状: 1 本を表示（${tripMap.data.shape.shape_id}）`
          : "形状: 0 本（この便は形状を持ちません）"
        : "形状: —"
      : routeMap.data
        ? describeRouteShapes({
            total: routeMap.data.shapes_total ?? routeMap.data.shapes.length,
            displayed: lines.length,
            truncated: routeMap.data.shapes_truncated,
            loading: false,
          })
        : "形状: —"
    : describeDatasetShapes({
        total: shapesQuery.data?.total ?? summary.data?.row_counts["shapes"] ?? null,
        withoutGeometry: shapesQuery.data?.total_without_geometry ?? null,
        inView: shapesQuery.data?.total_in_bbox ?? null,
        displayed: lines.length,
        truncated: shapesQuery.data?.truncated ?? false,
        layerVisible: showShapes,
        loading: showShapes && shapesQuery.isPending,
      });

  // 初回取得・再取得・失敗を分ける。取得中に「表示 0 件」と書くと
  // データが無いように見えるため、骨格か更新中表示に切り替える。
  const tripLoading = Boolean(tripPk) && tripMap.isPending;
  const routeLoading = Boolean(routePk && !tripPk) && routeMap.isPending;
  const baseLoading =
    !scoped &&
    ((showStops && stopsQuery.isPending) || (showShapes && shapesQuery.isPending));
  const mapLoading = scoped ? (tripPk ? tripLoading : routeLoading) : baseLoading;
  const mapRefreshing = scoped
    ? (tripPk
        ? tripMap.isFetching && tripMap.data !== undefined
        : routeMap.isFetching && routeMap.data !== undefined) ||
      (scopedStopsEmpty &&
        fallbackStopsQuery.isFetching &&
        fallbackStopsQuery.data !== undefined)
    : (showStops && stopsQuery.isFetching && stopsQuery.data !== undefined) ||
      (showShapes && shapesQuery.isFetching && shapesQuery.data !== undefined);
  const scopedDataReady = tripPk ? tripMap.data !== undefined : routeMap.data !== undefined;
  const stopsReady = scoped
    ? scopedDataReady &&
      (!scopedStopsEmpty || !showStops || fallbackStopsQuery.data !== undefined)
    : !showStops || stopsQuery.data !== undefined;
  const allStops = scoped ? null : summary.data?.row_counts.stops ?? null;
  const mapFailedWithoutData = scoped
    ? tripPk
      ? (tripMap.isError && tripMap.data === undefined) ||
        (scopedStopsEmpty &&
          showStops &&
          fallbackStopsQuery.isError &&
          fallbackStopsQuery.data === undefined)
      : (routeMap.isError && routeMap.data === undefined) ||
        (scopedStopsEmpty &&
          showStops &&
          fallbackStopsQuery.isError &&
          fallbackStopsQuery.data === undefined)
    : (showStops && stopsQuery.isError && stopsQuery.data === undefined) ||
      (showShapes && shapesQuery.isError && shapesQuery.data === undefined);

  const stopsCountText = stopsReady
    ? `停留所 ${stopPoints.length.toLocaleString()}件`
    : "停留所 —";

  return (
    <div className="space-y-3">
      <header>
        <h1 className="text-xl font-bold">地図</h1>
        <p className="mt-0.5 text-sm text-[var(--ui-text-muted)]">
          停留所・形状・便の経路を地図で確認します。
        </p>
      </header>
      <div className="grid gap-4 lg:grid-cols-[16rem_1fr]">
      {/* --- サイドバー --------------------------------------------------- */}
      <aside className="map-controls space-y-4 text-sm">
        <section>
          <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
            表示レイヤ
          </h2>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={showStops}
              onChange={(event) => setShowStops(event.target.checked)}
              disabled={scoped}
            />
            停留所
            <span className="ml-auto tabular-nums text-xs text-[var(--ui-text-muted)]">
              {summary.data ? (
                (summary.data.row_counts["stops"]?.toLocaleString() ?? "")
              ) : (
                <Skeleton className="h-3 w-8" />
              )}
            </span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={showShapes}
              onChange={(event) => setShowShapes(event.target.checked)}
              disabled={scoped}
            />
            形状
            <span className="ml-auto tabular-nums text-xs text-[var(--ui-text-muted)]">
              {summary.data ? (
                (summary.data.row_counts["shapes"]?.toLocaleString() ?? "")
              ) : (
                <Skeleton className="h-3 w-8" />
              )}
            </span>
          </label>
          <label className="flex items-center gap-2 text-[var(--ui-text-muted)]">
            <input type="checkbox" disabled />
            リアルタイム車両（未対応）
          </label>
        </section>

        {/* GIS分析データ(Basicプラン向け)。free では機能自体が無いのでカード
            ごと出さない。Project で有効化されている種別だけを候補に出す
            （実装計画 6章）。長くなりがちなので折りたたみにする。 */}
        {gisAnalysisAllowed && availableGisLayerTypes.length > 0 && (
          <section>
            <div className="mb-1 flex items-center gap-2">
              <h2 className="text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
                GIS分析データ
              </h2>
              <button
                type="button"
                onClick={() => setGisSectionOpen((previous) => !previous)}
                className="ml-auto rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
              >
                {gisSectionOpen ? "閉じる" : "開く"}
              </button>
            </div>

            {gisSectionOpen && (
              <div className="space-y-2">
                {availableGisLayerTypes.map((layerType) => (
                  <div key={layerType}>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={gisLayersChecked[layerType]}
                        disabled={scoped}
                        onChange={(event) =>
                          setGisLayersChecked((previous) => ({
                            ...previous,
                            [layerType]: event.target.checked,
                          }))
                        }
                      />
                      <span
                        className="inline-block h-2.5 w-2.5 rounded-full"
                        style={{ backgroundColor: GIS_LAYER_COLORS[layerType] }}
                      />
                      {GIS_LAYER_LABELS[layerType]}
                      {gisLayerFeatures[layerType].data && (
                        <span className="ml-auto tabular-nums text-xs text-[var(--ui-text-muted)]">
                          {(layerType === "school"
                            ? schoolFeaturesFiltered.length
                            : (gisLayerFeatures[layerType].data?.features.length ?? 0)
                          ).toLocaleString()}
                        </span>
                      )}
                    </label>

                    {/* 学校だけ、実データにある分類名(小学校・中学校 等)で
                        複数選択の絞り込みができる。分類名の列が無いデータ
                        (Shapefile手動アップロード等)では出さない */}
                    {layerType === "school" &&
                      gisLayersChecked.school &&
                      schoolCategories.length > 0 && (
                        <div className="ml-5 mt-1 flex flex-wrap gap-x-3 gap-y-0.5 border-l border-[var(--ui-border)] pl-2 text-xs">
                          {schoolCategories.map((category) => (
                            <label key={category} className="flex items-center gap-1">
                              <input
                                type="checkbox"
                                checked={!schoolCategoriesExcluded.has(category)}
                                onChange={(event) =>
                                  setSchoolCategoriesExcluded((previous) => {
                                    const next = new Set(previous);
                                    if (event.target.checked) next.delete(category);
                                    else next.add(category);
                                    return next;
                                  })
                                }
                              />
                              {category}
                            </label>
                          ))}
                        </div>
                      )}

                    {/* 人口メッシュだけ、指標(総数/年少人口 等)と年を選べる。
                        性別は取得元に男女別データが無いため提供しない */}
                    {layerType === "population_mesh" && gisLayersChecked.population_mesh && (
                      <div className="ml-5 mt-1 space-y-1.5 border-l border-[var(--ui-border)] pl-2">
                        <div className="flex gap-1">
                          <select
                            aria-label="人口メッシュの指標"
                            value={populationMeshIndicator}
                            onChange={(event) => setPopulationMeshIndicator(event.target.value)}
                            className="min-w-0 flex-1 rounded border border-[var(--ui-border)] px-1 py-0.5 text-xs bg-[var(--ui-surface)]"
                          >
                            {POPULATION_MESH_INDICATORS.map((indicator) => (
                              <option key={indicator.property} value={indicator.property}>
                                {indicator.label}
                              </option>
                            ))}
                          </select>
                          <select
                            aria-label="人口メッシュの年"
                            value={populationMeshYear ?? ""}
                            disabled={populationMeshYears.length === 0}
                            onChange={(event) => setPopulationMeshYear(event.target.value)}
                            className="w-20 rounded border border-[var(--ui-border)] px-1 py-0.5 text-xs disabled:opacity-50 bg-[var(--ui-surface)]"
                          >
                            {populationMeshYears.length === 0 ? (
                              <option value="">-</option>
                            ) : (
                              populationMeshYears.map((year) => (
                                <option key={year} value={year}>
                                  {year}年
                                </option>
                              ))
                            )}
                          </select>
                        </div>
                        {gisLayerFeatures.population_mesh.data && (
                          <GisPolygonLegend
                            features={gisLayerFeatures.population_mesh.data.features}
                            color={GIS_LAYER_COLORS.population_mesh}
                            unit="人"
                            {...(populationMeshColorProperty
                              ? { colorProperty: populationMeshColorProperty }
                              : {})}
                          />
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        )}

        <section>
          <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
            絞り込み
          </h2>
          <label className="block">
            <span className="text-xs font-semibold text-[var(--ui-text-muted)]">路線</span>
            <FilterableSelect
              className="mt-0.5"
              ariaLabel="路線"
              value={routePk ?? ""}
              onChange={(next) => update({ route_pk: next || null, trip_pk: null })}
              options={routeOptions.map((option) => ({ value: option.pk, label: option.label }))}
            />
          </label>

          <label className="mt-2 block">
            <span className="text-xs font-semibold text-[var(--ui-text-muted)]">便</span>
            <select
              value={tripPk ?? ""}
              onChange={(event) => update({ trip_pk: event.target.value || null })}
              disabled={!routePk}
              className="mt-0.5 w-full rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-1 text-sm disabled:opacity-50"
            >
              <option value="">すべて</option>
              {tripOptions.map((option) => (
                <option key={option.pk} value={option.pk}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>

          {scoped && (
            <button
              type="button"
              onClick={() => update({ route_pk: null, trip_pk: null })}
              className="mt-2 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs hover:bg-[var(--ui-surface-subtle)]"
            >
              絞り込みを解除
            </button>
          )}
        </section>

        {tripPk && tripMap.data && (
          <section className="rounded border border-[var(--ui-border)] p-2 text-xs">
            <p className="font-medium">{tripMap.data.trip.trip_id}</p>
            <p className="text-[var(--ui-text-muted)]">
              {tripMap.data.trip.trip_headsign ?? ""}
            </p>
            <p className="mt-1 text-[var(--ui-text-muted)]">
              停車 {tripMap.data.stops.length} / 形状{" "}
              {tripMap.data.shape ? `${tripMap.data.shape.point_count} 点` : "なし"}
            </p>
            {tripMap.data.shape === null && (
              <p className="mt-1 text-[var(--state-warning-text)]">
                この便は形状を持ちません（停留所のみ表示）。
              </p>
            )}
          </section>
        )}

        {zoom <= CLUSTER_MAX_ZOOM && (
          <section>
            <p className="text-xs text-[var(--ui-text-muted)]">
              広域表示では停留所を束ねています（拡大すると個別に表示）。
            </p>
          </section>
        )}

        {/* **座標が無い停留所は地図に出せない。** 件数を必ず見せる */}
        {missingCount > 0 && (
          <section className="rounded border border-[var(--state-warning-border)] bg-[var(--state-warning-bg)] p-2 text-xs">
            <p className="font-medium text-[var(--state-warning-text)]">
              座標未設定 {missingCount.toLocaleString()} 件
            </p>
            <p className="mt-0.5 text-[var(--state-warning-text)]">地図には表示できません。</p>
            <Link
              to={`/datasets/${datasetId}/tables/stops?f=stop_lat:isnull:true`}
              className="mt-1 inline-block underline"
            >
              表で確認する
            </Link>
          </section>
        )}
      </aside>

      {/* --- 地図 --------------------------------------------------------- */}
      <div className="space-y-2">
        <div className="relative h-[70vh] overflow-hidden rounded-[var(--radius-card)] border border-[var(--ui-border)] shadow-[var(--ui-shadow)]">
          <LeafletMap
            center={JAPAN_CENTER}
            zoom={JAPAN_ZOOM}
            // DOM ノードを作らない描画（設計書 C-4 の性能対策 1）
            preferCanvas
            className="h-full w-full"
          >
            <MapTileLayer state={tileState} />
            <InitialView bounds={initialBounds} focus={focus} />
            <MapBoundsWatcher
              onChange={(next, nextZoom) => {
                setBounds(next);
                setZoom(nextZoom);
              }}
            />
            {/* GIS分析データ。停留所・形状より下に描く(主役はあくまで GTFS 側) */}
            {availableGisLayerTypes.map((layerType) => {
              const data = gisLayerFeatures[layerType].data;
              if (!gisLayersChecked[layerType] || !data) return null;
              return GIS_LAYER_GEOMETRY_KIND[layerType] === "polygon" ? (
                <GisPolygonLayer
                  key={layerType}
                  features={data.features}
                  label={GIS_LAYER_LABELS[layerType]}
                  color={GIS_LAYER_COLORS[layerType]}
                  {...(layerType === "population_mesh" && populationMeshColorProperty
                    ? { colorProperty: populationMeshColorProperty }
                    : {})}
                />
              ) : (
                <GisPointLayer
                  key={layerType}
                  features={layerType === "school" ? schoolFeaturesFiltered : data.features}
                  label={GIS_LAYER_LABELS[layerType]}
                  color={GIS_LAYER_COLORS[layerType]}
                />
              );
            })}
            <ShapesLayer lines={lines} highlight={scoped} />
            <StopsLayer points={stopPoints} datasetId={datasetId} showSequence={showSequence} />
            {showStops && focusedStop && <FocusedStopLayer point={focusedStop} datasetId={datasetId} />}
          </LeafletMap>
          {tileState.failed && <TileErrorNotice onRetry={tileState.retry} />}
          {/* 凡例と表示件数は地図上に常時表示する */}
          <div className="pointer-events-none absolute right-3 top-3 z-[800] max-w-xs rounded-[var(--radius-card)] border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs shadow-[var(--ui-shadow-overlay)]">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-full border-2 border-white bg-[#38bdf8] shadow-[0_0_0_1px_#94a3b8]" />
                停留所
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block h-3 w-3 rounded-full border-2 border-white bg-[#0ea5e9] shadow-[0_0_0_1px_#94a3b8]" />
                駅・ターミナル
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block h-0.5 w-5 rounded bg-[#64748b]" />
                形状
              </span>
            </div>
            <p className="num mt-1 border-t border-[var(--ui-border)] pt-1 text-[var(--ui-text)]">
              {stopsReady ? stopsCountText : "停留所 —"} ／ {shapeSummaryText}
              {mapRefreshing ? "（更新中…）" : ""}
            </p>
          </div>
        </div>

        {/* **取得の失敗を無言にしない。** 0 件と失敗を区別できないと
            「地図に無いから存在しない」と誤解される（UI 設計 7章） */}
        {stopsQuery.isError && (
          <QueryError
            compact
            message="停留所を取得できませんでした。"
            error={stopsQuery.error}
            onRetry={() => void stopsQuery.refetch()}
          />
        )}
        {scopedStopsEmpty && showStops && fallbackStopsQuery.isError && (
          <QueryError
            compact
            message="停留所を取得できませんでした。"
            error={fallbackStopsQuery.error}
            onRetry={() => void fallbackStopsQuery.refetch()}
          />
        )}
        {scopedStopsEmpty && showStops && (
          <p className="text-xs text-[var(--ui-text-muted)]">
            この{tripPk ? "便" : "路線"}には停車がありません。登録済みの全停留所を表示しています。
          </p>
        )}
        {shapesQuery.isError && (
          <QueryError
            compact
            message="形状を取得できませんでした。"
            error={shapesQuery.error}
            onRetry={() => void shapesQuery.refetch()}
          />
        )}
        {tripMap.isError && (
          <QueryError
            compact
            message="選んだ便を取得できませんでした。"
            error={tripMap.error}
            onRetry={() => void tripMap.refetch()}
          />
        )}
        {routeMap.isError && (
          <QueryError
            compact
            message="選んだ路線を取得できませんでした。"
            error={routeMap.error}
            onRetry={() => void routeMap.refetch()}
          />
        )}

        {/* **打ち切りを隠さない**（API 設計 6-8） */}
        {truncated && (
          <p className="banner banner-warning inline-flex items-start gap-1.5">
            <Icon name="alertTriangle" size={14} className="mt-0.5" />
            <span>
              表示件数を制限しています（{truncationReasons.join(" / ")}）。
              地図を拡大すると表示が増える場合があります。
            </span>
          </p>
        )}

        {mapLoading ? (
          <p role="status" className="flex items-center gap-2 text-sm text-[var(--ui-text-muted)]">
            <Skeleton className="h-3 w-56" />
            <span>地図データを読み込み中…</span>
          </p>
        ) : mapFailedWithoutData ? (
          <p className="text-sm text-[var(--ui-text-muted)]">
            表示件数を取得できませんでした。上のエラー表示から再試行してください。
          </p>
        ) : allStops !== null ? (
          <p className="num text-xs text-[var(--ui-text-muted)]">
            全 {allStops.toLocaleString()} 件の停留所のうち、表示範囲内を表示しています。
          </p>
        ) : null}
      </div>
      </div>
    </div>
  );
}
