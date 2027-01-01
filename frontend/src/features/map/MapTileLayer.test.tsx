import { StrictMode } from "react";
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import L from "leaflet";
import { describe, expect, it, vi } from "vitest";

import { LeafletMap, useMap } from "../../lib/leafletMap";
import { tileConfig } from "./mapConfig";
import { MapTileLayer, TileErrorNotice } from "./MapTileLayer";
import { useTileLoadState } from "./useTileLoadState";

describe("MapTileLayer", () => {
  it("タイル取得失敗の日本語案内と再試行ボタンを出す", () => {
    const onRetry = vi.fn();
    render(<TileErrorNotice onRetry={onRetry} />);

    expect(screen.getByRole("alert").textContent).toContain(
      "地図タイルを読み込めませんでした",
    );
    fireEvent.click(screen.getByRole("button", { name: "再試行" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("再試行で失敗状態を解除し、タイルレイヤーを貼り直す", () => {
    const { result } = renderHook(() => useTileLoadState());
    expect(result.current.failed).toBe(false);
    expect(result.current.attempt).toBe(0);

    act(() => result.current.markFailed());
    expect(result.current.failed).toBe(true);

    act(() => result.current.retry());
    expect(result.current.failed).toBe(false);
    expect(result.current.attempt).toBe(1);
  });

  it("出典表記を渡して L.tileLayer を生成し、attempt が変わると貼り直す", () => {
    const tileLayerSpy = vi.spyOn(L, "tileLayer");
    const removeSpy = vi.spyOn(L.TileLayer.prototype, "remove");
    let map: L.Map | null = null;

    function Probe() {
      const value = useMap();
      map = value;
      return null;
    }

    function Host({ state }: { state: ReturnType<typeof useTileLoadState> }) {
      return (
        <LeafletMap center={[35, 139]} zoom={10} className="h-96">
          <Probe />
          <MapTileLayer state={state} />
        </LeafletMap>
      );
    }

    const { result } = renderHook(() => useTileLoadState());
    const { rerender, unmount } = render(<Host state={result.current} />);

    expect(tileLayerSpy).toHaveBeenCalledTimes(1);
    const [url, options] = tileLayerSpy.mock.calls[0] ?? [];
    expect(url).toBe(tileConfig.url);
    expect(options).toEqual({
      attribution: tileConfig.attribution,
      maxZoom: tileConfig.maxZoom,
    });
    expect(map).not.toBeNull();

    act(() => result.current.markFailed());
    expect(result.current.failed).toBe(true);

    rerender(<Host state={result.current} />);
    act(() => result.current.retry());
    rerender(<Host state={result.current} />);

    expect(result.current.failed).toBe(false);
    expect(tileLayerSpy).toHaveBeenCalledTimes(2);
    expect(removeSpy).toHaveBeenCalled();

    unmount();
  });

  it("貼り直した後に地図を動かしても、外したレイヤーへイベントが届かない", () => {
    let map: L.Map | null = null;
    function Probe() {
      map = useMap();
      return null;
    }
    const handlers = { markFailed: vi.fn(), clearFailed: vi.fn() };
    const host = (attempt: number) => (
      <StrictMode>
        <LeafletMap center={[35, 139]} zoom={10} className="h-96">
          <Probe />
          <MapTileLayer state={{ attempt, ...handlers }} />
        </LeafletMap>
      </StrictMode>
    );

    const { rerender } = render(host(0));
    rerender(host(1));

    expect(() => {
      map?.setView([36, 138], 5, { animate: false });
    }).not.toThrow();
    expect(map).not.toBeNull();
  });

  it("親の地図が先に破棄されても例外を出さない", () => {
    const state = {
      attempt: 0,
      markFailed: vi.fn(),
      clearFailed: vi.fn(),
    };
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    const { unmount } = render(
      <LeafletMap center={[35, 139]} zoom={10} className="h-96">
        <MapTileLayer state={state} />
      </LeafletMap>,
    );

    expect(() => unmount()).not.toThrow();
    expect(consoleError).not.toHaveBeenCalled();
  });
});
