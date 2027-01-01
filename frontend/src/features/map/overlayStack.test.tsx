import { act, render } from "@testing-library/react";
import L from "leaflet";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { GisFeature } from "../gis-layers/useGisLayers";
import { LeafletMap, useMap } from "../../lib/leafletMap";
import { GisPointLayer } from "./GisPointLayer";
import { GisPolygonLayer } from "./GisPolygonLayer";
import { ShapesLayer, StopsLayer } from "./StopsLayer";

const STOPS = [
  { pk: 1, stopId: "S1", stopName: "駅前", lat: 35, lon: 139, locationType: 0 },
] as unknown as Parameters<typeof StopsLayer>[0]["points"];
const LINES = [{ pk: 1, label: "SHP1", coordinates: [[138.9, 35], [139.1, 35]] as [number, number][] }];
const SCHOOLS: GisFeature[] = [
  { type: "Feature", id: 1, geometry: { type: "Point", coordinates: [139, 35] }, properties: { prefecture_code: "13" } },
];
const MESH: GisFeature[] = [
  {
    type: "Feature",
    id: 2,
    geometry: { type: "Polygon", coordinates: [[[138, 34], [140, 34], [140, 36], [138, 36], [138, 34]]] },
    properties: { prefecture_code: "13", PTN_2025: 1 },
  },
];

let map: L.Map;
function Probe() {
  map = useMap();
  return null;
}

/** Canvas が実際に描く順（下から上）。クリックの判定も同じ順で上を優先する。 */
function drawOrder(): string[] {
  type Order = { layer: L.Path; next: Order | null } | null;
  const canvases = new Set<{ _drawFirst: Order }>();
  map.eachLayer((layer) => {
    if (layer instanceof L.Canvas) canvases.add(layer as unknown as { _drawFirst: Order });
  });
  expect(canvases.size).toBe(1);
  const names: string[] = [];
  for (let node = [...canvases][0]?._drawFirst ?? null; node; node = node.next) {
    const { layer } = node;
    names.push(
      layer instanceof L.Polygon ? "面"
        : layer instanceof L.Polyline ? "線"
          : layer.options.fillColor === "blue" ? "GIS点" : "停留所",
    );
  }
  return names;
}

function Layers({ show }: { show: string[] }) {
  return (
    <LeafletMap center={[35, 139]} zoom={15} preferCanvas>
      <Probe />
      {show.includes("停留所") && <StopsLayer points={STOPS} datasetId={1} />}
      {show.includes("線") && <ShapesLayer lines={LINES} />}
      {show.includes("GIS点") && <GisPointLayer features={SCHOOLS} label="学校" color="blue" />}
      {show.includes("面") && <GisPolygonLayer features={MESH} label="人口" color="red" />}
    </LeafletMap>
  );
}

describe("地図レイヤの重なり順", () => {
  beforeEach(() => {
    // jsdom は Canvas に描けないので、何もしない描画先を渡す（順序だけを見る）
    const context = new Proxy({}, { get: () => () => undefined, set: () => true });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context as never);
  });

  it.each([
    [["停留所", "線", "GIS点", "面"]],
    [["面", "GIS点", "線", "停留所"]],
    [["線", "面", "停留所", "GIS点"]],
  ])("足した順 %j によらず、面・GIS点・線・停留所の順に描く", async (order) => {
    const view = render(<Layers show={[]} />);
    for (let count = 1; count <= order.length; count += 1) {
      view.rerender(<Layers show={order.slice(0, count)} />);
      await act(async () => {});
    }
    expect(drawOrder()).toEqual(["面", "GIS点", "線", "停留所"]);

    view.rerender(<Layers show={["停留所", "線"]} />);
    await act(async () => {});
    expect(drawOrder()).toEqual(["線", "停留所"]);
  });
});
