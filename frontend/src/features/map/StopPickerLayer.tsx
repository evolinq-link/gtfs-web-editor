import L from "leaflet";
import { useEffect, useMemo, useRef } from "react";
import { useMap } from "../../lib/leafletMap";

import { stackPath, OVERLAY_RANK, overlayCanvas } from "./overlayStack";
import type { StopPoint } from "./mapPoints";

/**
 * 停留所をクリックして順に選ぶためのレイヤ。
 *
 * MapPage の StopsLayer とは用途が違う（Popup ではなく選択）ため分けている。
 * Canvas の circleMarker で描き、DOM マーカーは作らない。
 */
export function StopPickerLayer({
  points,
  selectedPks,
  onPick,
}: {
  points: StopPoint[];
  selectedPks: Set<number>;
  onPick: (point: StopPoint) => void;
}) {
  const map = useMap();
  const renderer = overlayCanvas(map);
  const markersRef = useRef<Map<number, L.CircleMarker>>(new Map());
  const onPickRef = useRef(onPick);
  onPickRef.current = onPick;
  const selectedPksRef = useRef(selectedPks);
  selectedPksRef.current = selectedPks;

  useEffect(() => {
    const markersByPk = markersRef.current;
    markersByPk.clear();
    if (points.length === 0) return;

    const markers: L.CircleMarker[] = [];
    for (const point of points) {
      const selected = selectedPksRef.current.has(point.pk);
      const marker = L.circleMarker([point.lat, point.lon], {
        renderer,
        radius: selected ? 9 : 6,
        weight: selected ? 3 : 2,
        color: selected ? "#1d4ed8" : "#ffffff",
        fillColor: selected
          ? "#f59e0b"
          : point.locationType === 1
            ? "#0ea5e9"
            : "#38bdf8",
        fillOpacity: 0.95,
      });
      stackPath(map, marker, OVERLAY_RANK.stop);
      marker.on("click", (event) => {
        L.DomEvent.stopPropagation(event);
        onPickRef.current(point);
      });
      marker.on("mouseover", () => {
        map.getContainer().style.cursor = "pointer";
      });
      marker.on("mouseout", () => {
        map.getContainer().style.cursor = "";
      });
      marker.bindTooltip(
        `${point.stopName || "(名称なし)"}（${point.stopId}）`,
        { direction: "top", opacity: 0.95 },
      );
      markers.push(marker);
      // 同じ pk が重複して渡っても marker は 1 つに保つ
      if (!markersByPk.has(point.pk)) {
        markersByPk.set(point.pk, marker);
      }
    }

    const group = L.layerGroup(markers).addTo(map);
    return () => {
      group.remove();
      markersByPk.clear();
    };
  }, [points, map, renderer]);

  // 選択状態だけが変わったときは、マーカーを作り直さず色と大きさだけ変える
  useEffect(() => {
    const byPk = new Map(points.map((point) => [point.pk, point]));
    for (const [pk, marker] of markersRef.current) {
      const selected = selectedPks.has(pk);
      const point = byPk.get(pk);
      marker.setStyle({
        radius: selected ? 9 : 6,
        weight: selected ? 3 : 2,
        color: selected ? "#1d4ed8" : "#ffffff",
        fillColor: selected
          ? "#f59e0b"
          : point?.locationType === 1
            ? "#0ea5e9"
            : "#38bdf8",
        fillOpacity: 1,
      });
    }
  }, [selectedPks, points]);

  return null;
}

export interface SelectedStopOnMap {
  point: StopPoint;
  sequence: number;
}

/**
 * 選択済みの停留所を、順序ラベル付きで上に重ねる。
 *
 * 同じ停留所を 2 回選んだ折り返し便では、1 つの点に複数の順序をまとめて出す。
 * クリックは下の StopPickerLayer に通す（interactive: false）。
 */
export function SelectedStopsLayer({
  selections,
}: {
  selections: SelectedStopOnMap[];
}) {
  const map = useMap();
  const renderer = overlayCanvas(map);

  const grouped = useMemo(() => {
    const byPk = new Map<
      number,
      { point: StopPoint; sequences: number[] }
    >();
    for (const item of selections) {
      const entry = byPk.get(item.point.pk);
      if (entry) entry.sequences.push(item.sequence);
      else byPk.set(item.point.pk, { point: item.point, sequences: [item.sequence] });
    }
    return [...byPk.values()];
  }, [selections]);

  useEffect(() => {
    if (grouped.length === 0) return;

    const markers = grouped.map(({ point, sequences }) => {
      const marker = L.circleMarker([point.lat, point.lon], {
        renderer,
        radius: 9,
        weight: 3,
        color: "#ffffff",
        fillColor: "#f59e0b",
        fillOpacity: 1,
        interactive: false,
      });
      stackPath(map, marker, OVERLAY_RANK.stop);
      marker.bindTooltip(sequences.join("・"), {
        permanent: true,
        direction: "top",
        className: "gtfs-sequence-label",
      });
      return marker;
    });

    const group = L.layerGroup(markers).addTo(map);
    return () => {
      for (const marker of markers) marker.unbindTooltip();
      group.remove();
    };
  }, [grouped, map, renderer]);

  return null;
}
