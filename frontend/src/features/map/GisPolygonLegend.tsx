import { useMemo } from "react";

import type { GisFeature } from "../gis-layers/useGisLayers";
import { BUCKET_COUNT, computeColorScale, fillOpacityOf } from "./polygonColorScale";

/**
 * GISポリゴンレイヤ(メッシュ系)の凡例。
 *
 * `GisPolygonLayer` と同じ分位数スケール(`polygonColorScale.ts`)を使うため、
 * 地図上の塗り分けと凡例の区切りが必ず一致する。
 */
interface GisPolygonLegendProps {
  features: GisFeature[];
  color: string;
  colorProperty?: string;
  /** 値の単位・接尾辞(例: "人")。 */
  unit?: string;
}

export function GisPolygonLegend({ features, color, colorProperty, unit = "" }: GisPolygonLegendProps) {
  const scale = useMemo(
    () => computeColorScale(features, colorProperty),
    [features, colorProperty],
  );

  if (!scale) {
    return <p className="text-xs text-slate-500 dark:text-slate-400">数値属性が見つかりませんでした。</p>;
  }

  const boundaries = [scale.min, ...scale.breaks, scale.max];

  return (
    <ul className="space-y-0.5 text-xs">
      {Array.from({ length: BUCKET_COUNT }, (_, bucket) => {
        const lower = boundaries[bucket];
        const upper = boundaries[bucket + 1];
        if (lower === undefined || upper === undefined) return null;
        return (
          <li key={bucket} className="flex items-center gap-1.5">
            <span
              className="inline-block h-3 w-4 shrink-0 rounded-sm border border-black/10"
              style={{ backgroundColor: color, opacity: fillOpacityOf(bucket) }}
            />
            <span className="tabular-nums text-slate-600 dark:text-slate-400">
              {Math.round(lower).toLocaleString()} 〜 {Math.round(upper).toLocaleString()}
              {unit}
            </span>
          </li>
        );
      })}
    </ul>
  );
}
