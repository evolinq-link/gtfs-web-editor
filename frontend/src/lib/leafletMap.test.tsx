import { StrictMode, useEffect } from "react";
import { act, render, screen } from "@testing-library/react";
import L from "leaflet";
import { describe, expect, it, vi } from "vitest";

import { LeafletMap, useMap, useMapEvents } from "./leafletMap";

function MapProbe({ onMap }: { onMap?: (map: L.Map) => void }) {
  const map = useMap();
  useEffect(() => {
    onMap?.(map);
  }, [map, onMap]);
  return <div data-testid="map-probe" />;
}

describe("LeafletMap", () => {
  it("地図を生成して子を描画し、破棄時に remove を呼ぶ", () => {
    const removeSpy = vi.spyOn(L.Map.prototype, "remove");
    let map: L.Map | null = null;
    const { rerender, unmount } = render(
      <LeafletMap center={[35, 139]} zoom={10} className="h-96">
        <MapProbe
          onMap={(value) => {
            map = value;
          }}
        />
      </LeafletMap>,
    );

    expect(screen.getByTestId("map-probe")).toBeInTheDocument();
    expect(map).not.toBeNull();
    const created = map as unknown as L.Map;
    expect(created.getCenter().lat).toBeCloseTo(35);
    expect(created.getCenter().lng).toBeCloseTo(139);
    expect(created.getZoom()).toBe(10);

    rerender(
      <LeafletMap center={[40, 150]} zoom={12} className="h-96">
        <MapProbe
          onMap={(value) => {
            map = value;
          }}
        />
      </LeafletMap>,
    );
    expect(map).toBe(created);
    expect(created.getCenter().lat).toBeCloseTo(35);
    expect(created.getCenter().lng).toBeCloseTo(139);
    expect(created.getZoom()).toBe(10);

    unmount();
    expect(removeSpy).toHaveBeenCalledTimes(1);
  });

  it("StrictMode で effect が 2 回走っても初期化エラーにならない", () => {
    const removeSpy = vi.spyOn(L.Map.prototype, "remove");
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    const maps: L.Map[] = [];

    const { unmount } = render(
      <StrictMode>
        <LeafletMap center={[35, 139]} zoom={10} className="h-96">
          <MapProbe
            onMap={(value) => {
              maps.push(value);
            }}
          />
        </LeafletMap>
      </StrictMode>,
    );

    expect(screen.getByTestId("map-probe")).toBeInTheDocument();
    expect(maps.length).toBeGreaterThanOrEqual(2);
    expect(consoleError).not.toHaveBeenCalled();
    unmount();
    expect(removeSpy.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("LeafletMap の外で useMap を呼ぶと例外になる", () => {
    function Outside() {
      useMap();
      return null;
    }
    vi.spyOn(console, "error").mockImplementation(() => {});

    expect(() => render(<Outside />)).toThrow(/LeafletMap/);
  });
});

describe("useMapEvents", () => {
  it("常に最新のハンドラを呼び、破棄時は自分が登録した分だけ解除する", () => {
    const first = vi.fn();
    const second = vi.fn();
    const parent = vi.fn();
    let map: L.Map | null = null;

    function Child({ handler }: { handler: () => void }) {
      useMapEvents({ moveend: handler });
      return null;
    }

    function Parent() {
      useMapEvents({ moveend: parent });
      return null;
    }

    function Host({
      childHandler,
      showChild,
    }: {
      childHandler: () => void;
      showChild: boolean;
    }) {
      return (
        <LeafletMap center={[35, 139]} zoom={10} className="h-96">
          <MapProbe
            onMap={(value) => {
              map = value;
            }}
          />
          <Parent />
          {showChild && <Child handler={childHandler} />}
        </LeafletMap>
      );
    }

    const { rerender, unmount } = render(<Host childHandler={first} showChild />);
    const created = map as unknown as L.Map;

    act(() => {
      created.fire("moveend");
    });
    expect(first).toHaveBeenCalledTimes(1);
    expect(parent).toHaveBeenCalledTimes(1);

    first.mockClear();
    parent.mockClear();
    rerender(<Host childHandler={second} showChild />);
    act(() => {
      created.fire("moveend");
    });
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
    expect(parent).toHaveBeenCalledTimes(1);

    second.mockClear();
    parent.mockClear();
    rerender(<Host childHandler={second} showChild={false} />);
    act(() => {
      created.fire("moveend");
    });
    expect(second).not.toHaveBeenCalled();
    expect(parent).toHaveBeenCalledTimes(1);

    unmount();
  });
});
