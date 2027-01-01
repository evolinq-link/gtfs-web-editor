import type { GisFeature } from "../gis-layers/useGisLayers";

/**
 * GISポリゴンレイヤ(メッシュ系)の色分けスケール。
 *
 * `GisPolygonLayer`(実際の塗り分け)と `GisPolygonLegend`(凡例表示)の
 * 両方から同じ計算を使う。取得した feature 集合自身の値域から都度計算する
 * 簡易な分位数スケールに留める(サーバ側の分類・凡例の作り込みは行わない)。
 */

export const BUCKET_COUNT = 5;

/** 数値属性が指定されなかった場合に、最初に見つかった数値列を使う。 */
export function pickNumericProperty(features: GisFeature[]): string | null {
  const keys = new Set<string>();
  for (const feature of features) {
    for (const key of Object.keys(feature.properties)) {
      if (key !== "prefecture_code") keys.add(key);
    }
  }
  for (const key of keys) {
    const numericCount = features.filter(
      (feature) => typeof feature.properties[key] === "number",
    ).length;
    if (numericCount > 0 && numericCount >= features.length * 0.5) return key;
  }
  return null;
}

export function quantileBreaks(values: number[], buckets: number): number[] {
  const sorted = [...values].sort((a, b) => a - b);
  const breaks: number[] = [];
  for (let i = 1; i < buckets; i += 1) {
    const index = Math.floor((sorted.length - 1) * (i / buckets));
    const value = sorted[index];
    if (value !== undefined) breaks.push(value);
  }
  return breaks;
}

export function bucketOf(value: number, breaks: number[]): number {
  let bucket = 0;
  for (const boundary of breaks) {
    if (value > boundary) bucket += 1;
  }
  return bucket;
}

export function fillOpacityOf(bucket: number | null): number {
  return bucket === null ? 0.25 : 0.15 + (bucket / BUCKET_COUNT) * 0.65;
}

export interface ColorScale {
  property: string;
  breaks: number[];
  min: number;
  max: number;
}

/** `colorProperty` を指定しない場合は自動検出する(elevation_slope_mesh 等)。 */
export function computeColorScale(
  features: GisFeature[],
  colorProperty?: string,
): ColorScale | null {
  const property = colorProperty ?? pickNumericProperty(features);
  if (!property) return null;

  const values = features
    .map((feature) => feature.properties[property])
    .filter((value): value is number => typeof value === "number");
  if (values.length === 0) return null;

  return {
    property,
    breaks: quantileBreaks(values, BUCKET_COUNT),
    min: Math.min(...values),
    max: Math.max(...values),
  };
}
