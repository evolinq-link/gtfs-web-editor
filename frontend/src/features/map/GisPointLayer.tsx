import L from "leaflet";
import "leaflet.markercluster";
import { useEffect } from "react";
import { escapeHtml } from "../../lib/escapeHtml";
import { useMap } from "../../lib/leafletMap";

import { describePropertyValue } from "../gis-layers/gisLayerTypes";
import type { GisFeature } from "../gis-layers/useGisLayers";
import { CLUSTER_MAX_ZOOM } from "./mapConfig";
import { OVERLAY_RANK, overlayCanvas, stackPath } from "./overlayStack";

/**
 * GIS分析レイヤ(点系: 学校・医療機関・地価・駅別乗降客数)の描画。
 *
 * `StopsLayer` と同じ手口（`L.circleMarker` + Canvas renderer、広域では
 * クラスタリング）を踏襲する。属性はレイヤ種別ごとに異なる任意の JSONB
 * なので、Popup は key/value を汎用的に列挙する。
 */

function popupHtml(feature: GisFeature, label: string): string {
  const rows = Object.entries(feature.properties)
    .filter(([key]) => key !== "prefecture_code")
    .slice(0, 20)
    .map(
      ([key, value]) =>
        `<div class="text-xs"><span class="text-[var(--ui-text-muted)]">${escapeHtml(key)}</span>: ${escapeHtml(
          describePropertyValue(value),
        )}</div>`,
    )
    .join("");
  return `<div class="font-medium">${escapeHtml(label)}</div>${rows}`;
}

interface GisPointLayerProps {
  features: GisFeature[];
  label: string;
  color: string;
}

export function GisPointLayer({ features, label, color }: GisPointLayerProps) {
  const map = useMap();

  useEffect(() => {
    const points = features.filter(
      (feature): feature is GisFeature & { geometry: { type: "Point"; coordinates: [number, number] } } =>
        feature.geometry?.type === "Point",
    );
    if (points.length === 0) return;

    const markers = points.map((feature) => {
      const [lon, lat] = feature.geometry.coordinates;
      const marker = L.circleMarker([lat, lon], {
        renderer: overlayCanvas(map),
        radius: 5,
        weight: 1,
        color,
        fillColor: color,
        fillOpacity: 0.85,
      });
      stackPath(map, marker, OVERLAY_RANK.gisPoint);
      // **クリックされるまでHTML文字列を作らない。** 数百〜数千件ぶん
      // 毎回文字列組み立てを行うのは、開かれるのが高々1件であることを
      // 考えると無駄が大きい
      marker.bindPopup(() => popupHtml(feature, label));
      return marker;
    });

    const useCluster = map.getZoom() <= CLUSTER_MAX_ZOOM && points.length > 200;
    const group = useCluster
      ? L.markerClusterGroup({
          chunkedLoading: true,
          showCoverageOnHover: false,
          maxClusterRadius: 60,
        })
      : L.layerGroup();

    if (useCluster) {
      (group as L.MarkerClusterGroup).addLayers(markers);
    } else {
      for (const marker of markers) group.addLayer(marker);
    }
    group.addTo(map);

    return () => {
      group.remove();
    };
  }, [features, map, label, color]);

  return null;
}
