import type { GeoFeature, TripMapStop } from "./useGeoData";

/**
 * 地図に描く点の形と、API 応答からの変換。
 *
 * レイヤのコンポーネントと分けているのは、**GeoJSON の [経度, 緯度] を
 * Leaflet の [緯度, 経度] へ入れ替える箇所を 1 つに閉じる**ためである。
 * 取り違えると日本のデータが海の上に描かれる。
 */

export interface StopPoint {
  pk: number;
  stopId: string;
  stopName: string;
  /** Trip を選んでいるときだけ入る（順序と時刻を Popup に出す）。 */
  sequence?: number | undefined;
  arrival?: string | undefined;
  departure?: string | undefined;
  reading?: string | undefined;
  locationType: number | null;
  lat: number;
  lon: number;
}

export function featuresToPoints(features: GeoFeature[]): StopPoint[] {
  const points: StopPoint[] = [];
  for (const feature of features) {
    const geometry = feature.geometry;
    if (!geometry || geometry.type !== "Point") continue;
    const [lon, lat] = geometry.coordinates;
    const properties = feature.properties;
    points.push({
      pk: feature.id,
      stopId: typeof properties["stop_id"] === "string" ? properties["stop_id"] : "",
      stopName: typeof properties["stop_name"] === "string" ? properties["stop_name"] : "",
      locationType:
        typeof properties["location_type"] === "number" ? properties["location_type"] : null,
      lat,
      lon,
    });
  }
  return points;
}

export function tripStopsToPoints(stops: TripMapStop[]): StopPoint[] {
  const points: StopPoint[] = [];
  for (const item of stops) {
    if (!item.geometry || !item.stop) continue;
    const [lon, lat] = item.geometry.coordinates;
    points.push({
      pk: item.stop.pk,
      stopId: item.stop.stop_id,
      stopName: item.stop.stop_name ?? "",
      sequence: item.stop_sequence,
      arrival: item.arrival_time,
      departure: item.departure_time,
      locationType: null,
      lat,
      lon,
    });
  }
  return points;
}

/**
 * 2 点間の距離（メートル）。
 *
 * 停留所を動かしたときに「どれだけ動かしたか」を確認画面へ出すために使う。
 * 数 m の移動と数 km の移動を数字で見分けられないと、押し間違いに気付けない。
 */
export function distanceM(
  from: { lat: number; lon: number },
  to: { lat: number; lon: number },
): number {
  const EARTH_RADIUS_M = 6_371_000;
  const lat1 = (from.lat * Math.PI) / 180;
  const lat2 = (to.lat * Math.PI) / 180;
  const dLat = lat2 - lat1;
  const dLon = ((to.lon - from.lon) * Math.PI) / 180;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}
