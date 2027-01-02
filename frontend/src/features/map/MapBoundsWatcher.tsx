import type L from "leaflet";
import { useEffect, useRef } from "react";
import { useMapEvents } from "../../lib/leafletMap";

import { BBOX_DEBOUNCE_MS } from "./mapConfig";
import type { Bounds } from "./useGeoData";

/**
 * 地図の移動を監視して bbox を報告する。移動中は取得しない。
 *
 * MapPage と Shape Editor の停留所選択で同じ挙動を使うため、ここにまとめる。
 */
export function MapBoundsWatcher({
  onChange,
}: {
  onChange: (bounds: Bounds, zoom: number) => void;
}) {
  const timer = useRef<number | null>(null);

  const report = (map: L.Map) => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    // `moveend` から少し待つ。ドラッグ中に毎フレーム取得すると
    // リクエストが溢れる（UI 設計 7章の再取得の抑制）。
    timer.current = window.setTimeout(() => {
      const bounds = map.getBounds();
      onChange(
        {
          minLon: bounds.getWest(),
          minLat: bounds.getSouth(),
          maxLon: bounds.getEast(),
          maxLat: bounds.getNorth(),
        },
        map.getZoom(),
      );
    }, BBOX_DEBOUNCE_MS);
  };

  const map = useMapEvents({
    moveend: () => report(map),
    zoomend: () => report(map),
  });

  useEffect(() => {
    report(map);
    return () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    };
    // 初回だけ現在の表示範囲を報告する
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return null;
}
