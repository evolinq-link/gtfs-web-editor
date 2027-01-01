/* eslint-disable react-refresh/only-export-components -- Leaflet の地図部品とフックを 1 か所にまとめる */
import L from "leaflet";
import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

const MapContext = createContext<L.Map | null>(null);

export function useMap(): L.Map {
  const map = useContext(MapContext);
  if (map === null) {
    throw new Error("useMap は LeafletMap の内側で使ってください。");
  }
  return map;
}

export interface LeafletMapProps {
  center: L.LatLngExpression;
  zoom: number;
  preferCanvas?: boolean;
  className?: string;
  children?: ReactNode;
}

/**
 * Leaflet の地図を React のライフサイクルに合わせて生成・破棄する最小の部品。
 *
 * `center` / `zoom` / `preferCanvas` は初期値としてだけ使い、変わっても地図を
 * 動かさない。地図の生成後に子を描画し、破棄時は `map.remove()` を呼ぶ。
 */
export function LeafletMap({
  center,
  zoom,
  preferCanvas = false,
  className,
  children,
}: LeafletMapProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const initialRef = useRef({ center, zoom, preferCanvas });
  const [map, setMap] = useState<L.Map | null>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (container === null) return;

    const instance = L.map(container, {
      center: initialRef.current.center,
      zoom: initialRef.current.zoom,
      preferCanvas: initialRef.current.preferCanvas,
    });
    setMap(instance);

    return () => {
      setMap(null);
      instance.remove();
    };
  }, []);

  return (
    <div ref={containerRef} className={className}>
      {map !== null && (
        <MapContext.Provider value={map}>{children}</MapContext.Provider>
      )}
    </div>
  );
}

/**
 * ハンドラを地図へ登録し、常に最新の描画時のハンドラを呼ぶ。
 * 破棄時は自分が登録したハンドラだけを解除する。
 */
export function useMapEvents(handlers: L.LeafletEventHandlerFnMap): L.Map {
  const map = useMap();
  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;
  const eventNames = Object.keys(handlers).sort();
  const eventKey = eventNames.join("\u0000");

  useEffect(() => {
    if (eventNames.length === 0) return;

    const registered: Record<string, (event: L.LeafletEvent) => void> = {};
    for (const name of eventNames) {
      registered[name] = (event) => {
        const current = (
          handlersRef.current as Record<
            string,
            ((event: L.LeafletEvent) => void) | undefined
          >
        )[name];
        current?.(event);
      };
    }
    map.on(registered as L.LeafletEventHandlerFnMap);

    return () => {
      try {
        map.off(registered as L.LeafletEventHandlerFnMap);
      } catch {
        // 親の map.remove() が子の解放より先に走ることがある。
      }
    };
    // eventNames は eventKey と同等。毎描画で変わる配列参照を依存にしない。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, eventKey]);

  return map;
}
