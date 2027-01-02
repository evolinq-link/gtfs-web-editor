import L from "leaflet";
import "leaflet.markercluster";
import { useEffect, useRef } from "react";
import { escapeHtml } from "../../lib/escapeHtml";
import { useMap } from "../../lib/leafletMap";

import { CLUSTER_MAX_ZOOM } from "./mapConfig";
import type { StopPoint } from "./mapPoints";
import { OVERLAY_RANK, overlayCanvas, stackPath } from "./overlayStack";

/**
 * 停留所レイヤ（UI 設計 7章 / 設計書 C-4）。
 *
 * **DOM のマーカーを作らない。** 5,000 点を `L.Marker`（DOM 要素）で描くと
 * 操作できなくなる。`L.circleMarker` を Canvas renderer に載せる。
 *
 * 広域（ズーム 13 以下）ではクラスタリングする。広域で個々の点を
 * 描いても読めないため、束ねた方が速いうえに分かりやすい。
 *
 * 地図コンポーネントの宣言的 API を使わず命令的に扱っているのは、
 * markercluster を地図のライフサイクルに合わせて自前で生成・破棄するためである。
 * レイヤの生成・破棄をここに閉じ込め、他の画面へ漏らさない。
 */

/** Popup の中身（UI 設計 7章）。停留所 ID・名称・読み仮名・順序・時刻。 */
function popupHtml(point: StopPoint, datasetId: number): string {
  const rows: string[] = [
    `<div class="font-medium">${escapeHtml(point.stopName || "(名称なし)")}</div>`,
    `<div class="text-xs text-[var(--ui-text-muted)]">${escapeHtml(point.stopId)}</div>`,
  ];
  if (point.reading) {
    rows.push(`<div class="text-xs">${escapeHtml(point.reading)}</div>`);
  }
  if (point.sequence !== undefined) {
    rows.push(
      `<div class="text-xs">順序 ${point.sequence} / ${escapeHtml(point.arrival ?? "")}</div>`,
    );
  }
  rows.push(
    `<a class="text-xs text-[var(--ui-accent)] underline" href="/datasets/${datasetId}/tables/stops?f=stop_id:eq:${encodeURIComponent(
      point.stopId,
    )}">表で開く</a>`,
  );
  return rows.join("");
}

interface StopsLayerProps {
  points: StopPoint[];
  datasetId: number;
  /** Trip 表示のとき順序ラベルを出す。 */
  showSequence?: boolean;
}

export function StopsLayer({ points, datasetId, showSequence = false }: StopsLayerProps) {
  const map = useMap();
  const layerRef = useRef<L.LayerGroup | null>(null);
  const clusterRef = useRef<L.MarkerClusterGroup | null>(null);
  // 地図で 1 枚の Canvas を共有する。マーカーごとに作ると意味がない
  const renderer = overlayCanvas(map);

  useEffect(() => {
    // 前回のレイヤを捨てる（点の集合が変わるたびに作り直す）
    layerRef.current?.remove();
    clusterRef.current?.remove();
    layerRef.current = null;
    clusterRef.current = null;

    if (points.length === 0) return;

    const markers = points.map((point) => {
      const marker = L.circleMarker([point.lat, point.lon], {
        renderer,
        // 親駅（location_type=1）は少し大きく描いて区別する
        radius: point.locationType === 1 ? 8 : 6,
        weight: 2,
        color: "#ffffff",
        fillColor: point.locationType === 1 ? "#0ea5e9" : "#38bdf8",
        fillOpacity: 0.95,
      });
      stackPath(map, marker, OVERLAY_RANK.stop);
      marker.bindPopup(popupHtml(point, datasetId));
      // 同じ名前の標柱が多いため、ホバーでも名称と stop_id を出す
      marker.bindTooltip(
        `${escapeHtml(point.stopName || "(名称なし)")}（${escapeHtml(point.stopId)}）`,
        { direction: "top", opacity: 0.95 },
      );
      marker.on("mouseover", () => {
        map.getContainer().style.cursor = "pointer";
      });
      marker.on("mouseout", () => {
        map.getContainer().style.cursor = "";
      });

      if (showSequence && point.sequence !== undefined) {
        marker.bindTooltip(String(point.sequence), {
          permanent: true,
          direction: "top",
          className: "gtfs-sequence-label",
        });
      }
      return marker;
    });

    const useCluster = map.getZoom() <= CLUSTER_MAX_ZOOM && points.length > 200;

    if (useCluster) {
      const cluster = L.markerClusterGroup({
        chunkedLoading: true,
        showCoverageOnHover: false,
        maxClusterRadius: 60,
      });
      cluster.addLayers(markers);
      cluster.addTo(map);
      clusterRef.current = cluster;
    } else {
      const group = L.layerGroup(markers);
      group.addTo(map);
      layerRef.current = group;
    }

    return () => {
      layerRef.current?.remove();
      clusterRef.current?.remove();
      layerRef.current = null;
      clusterRef.current = null;
    };
  }, [points, map, renderer, datasetId, showSequence]);

  return null;
}

/** 選択された停留所は通常の取得上限やクラスタとは独立して描く。 */
export function FocusedStopLayer({ point, datasetId }: { point: StopPoint; datasetId: number }) {
  const map = useMap();
  useEffect(() => {
    map.setView([point.lat, point.lon], Math.max(map.getZoom(), 16));
    const marker = L.circleMarker([point.lat, point.lon], {
      pane: "markerPane",
      renderer: L.svg({ pane: "markerPane" }),
      radius: 11,
      weight: 3,
      color: "#ffffff",
      fillColor: "#2563eb",
      fillOpacity: 1,
    }).addTo(map);
    marker.bindPopup(popupHtml(point, datasetId), { autoPan: false });
    marker.bindTooltip(
      "対象停留所 " + escapeHtml(point.stopName || point.stopId),
      { permanent: true, direction: "right", offset: [10, 0] },
    );
    // StrictMode の再マウントでもツールチップを残さない
    return () => {
      marker.unbindTooltip();
      marker.unbindPopup();
      marker.remove();
    };
  }, [datasetId, map, point]);
  return null;
}

interface ShapesLayerProps {
  lines: { pk: number; label: string; coordinates: [number, number][]; color?: string | null }[];
  /** 強調表示（Trip / Route 選択時）。 */
  highlight?: boolean;
}

/**
 * Shape レイヤ。GeoJSON の座標は [経度, 緯度] だが Leaflet は [緯度, 経度]。
 * **ここで必ず入れ替える。** 取り違えると日本のデータが海の上に描かれる。
 */
export function ShapesLayer({ lines, highlight = false }: ShapesLayerProps) {
  const map = useMap();
  const renderer = overlayCanvas(map);

  useEffect(() => {
    if (lines.length === 0) return;

    // 形状線の白い縁取りは、重なり順を保つため専用の SVG ペイン（キャンバスの下）に描く。
    if (map.getPane("shapeCasing") === undefined) {
      const pane = map.createPane("shapeCasing");
      pane.style.zIndex = "395";
      pane.style.pointerEvents = "none";
    }
    const casingRenderer = L.svg({ pane: "shapeCasing" });
    const polylines = lines.flatMap((line) => {
      const latLngs = line.coordinates.map(([lon, lat]) => [lat, lon] as [number, number]);
      const lineWeight = highlight ? 4 : 2;
      const casing = L.polyline(latLngs, {
        renderer: casingRenderer,
        color: "#ffffff",
        weight: lineWeight + 3,
        opacity: 0.95,
      });
      const polyline = L.polyline(latLngs, {
        renderer,
        color: line.color ? `#${line.color}` : highlight ? "#2563eb" : "#64748b",
        weight: lineWeight,
        opacity: highlight ? 0.95 : 0.75,
      });
      stackPath(map, polyline, OVERLAY_RANK.shape);
      return [casing, polyline.bindPopup(escapeHtml(line.label))];
    });

    const group = L.layerGroup(polylines);
    group.addTo(map);

    return () => {
      group.remove();
    };
  }, [lines, map, renderer, highlight]);

  return null;
}
