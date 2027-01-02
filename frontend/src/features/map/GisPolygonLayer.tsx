import L from "leaflet";
import { useEffect, useMemo } from "react";
import { escapeHtml } from "../../lib/escapeHtml";
import { useMap } from "../../lib/leafletMap";

import { describePropertyValue } from "../gis-layers/gisLayerTypes";
import type { GisFeature } from "../gis-layers/useGisLayers";
import { OVERLAY_RANK, overlayCanvas, stackPath } from "./overlayStack";
import { bucketOf, computeColorScale, fillOpacityOf } from "./polygonColorScale";

/**
 * GIS分析レイヤ(メッシュ系: 人口メッシュ・標高傾斜度メッシュ)の描画。
 *
 * **このコードベース初のポリゴン描画。** `L.geoJSON` を使う（Leaflet が
 * GeoJSON の座標順（経度・緯度）を内部で正しく解釈するため、`ShapesLayer`
 * のような手動の座標入れ替えは不要）。
 *
 * 色分けは `colorProperty` を指定すればその属性で行う(人口メッシュの
 * 指標・年切り替え等)。指定が無ければ、取得した feature 集合から数値属性を
 * 自動検出する(標高・傾斜度メッシュ等、属性名が種別ごとに定まらないもの向け)。
 * どちらも値域から都度計算する簡易な分位数スケールに留める(`GisPolygonLegend`
 * と同じ計算を共有する — `polygonColorScale.ts`)。
 */

interface GisPolygonLayerProps {
  features: GisFeature[];
  label: string;
  color: string;
  /** 色分けに使う属性名。省略すると自動検出する。 */
  colorProperty?: string;
}

/** Popup本文。クリックされた1件だけ遅延生成する(`bindPopup` に関数を渡す)。 */
function popupHtml(properties: Record<string, unknown>, label: string): string {
  const rows = Object.entries(properties)
    .filter(([key]) => key !== "__id" && key !== "prefecture_code")
    .slice(0, 20)
    .map(
      ([key, value]) =>
        `<div class="text-xs"><span class="text-[var(--ui-text-muted)]">${escapeHtml(
          key,
        )}</span>: ${escapeHtml(describePropertyValue(value))}</div>`,
    )
    .join("");
  return `<div class="font-medium">${escapeHtml(label)}</div>${rows}`;
}

export function GisPolygonLayer({ features, label, color, colorProperty }: GisPolygonLayerProps) {
  const map = useMap();
  // 停留所などと同じ共有 Canvas renderer を明示する(`overlayStack.ts`)。
  // 地図の `preferCanvas` に暗黙で頼らず、確実に DOM(SVG)ではなく
  // Canvas へ描く(要素数が多いメッシュ系レイヤでの描画コストを抑える)
  const renderer = overlayCanvas(map);

  const scale = useMemo(
    () => computeColorScale(features, colorProperty),
    [features, colorProperty],
  );

  useEffect(() => {
    const polygons = features.filter(
      (feature) => feature.geometry?.type === "Polygon" || feature.geometry?.type === "MultiPolygon",
    );
    if (polygons.length === 0) return;

    const collection: GeoJSON.FeatureCollection = {
      type: "FeatureCollection",
      features: polygons.map((feature) => ({
        type: "Feature",
        properties: { ...feature.properties, __id: feature.id },
        // GeoJSON 型注釈は Leaflet 側の型定義に合わせる(実体はサーバの GeoJSON)
        geometry: feature.geometry as GeoJSON.Geometry,
      })),
    };

    const layer = L.geoJSON(collection, {
      style: (geoJsonFeature) => {
        const value = scale
          ? (geoJsonFeature?.properties as Record<string, unknown> | undefined)?.[scale.property]
          : undefined;
        const bucket = typeof value === "number" ? bucketOf(value, scale?.breaks ?? []) : null;
        return {
          renderer,
          color,
          weight: 1,
          fillColor: color,
          fillOpacity: fillOpacityOf(bucket),
        };
      },
      onEachFeature: (geoJsonFeature, layer_) => {
        stackPath(map, layer_ as L.Path, OVERLAY_RANK.gisPolygon);
        // **クリックされるまでHTML文字列を作らない。** 要素数ぶん毎回
        // 文字列組み立てを行うのは、開かれるのが高々1件であることを
        // 考えると無駄が大きい
        const properties = (geoJsonFeature.properties ?? {}) as Record<string, unknown>;
        layer_.bindPopup(() => popupHtml(properties, label));
      },
    });

    layer.addTo(map);
    return () => {
      layer.remove();
    };
  }, [features, map, color, scale, label, renderer]);

  return null;
}
