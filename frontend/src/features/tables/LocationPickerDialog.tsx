// **この画面でも Leaflet の CSS を読む。** 各ページが自分で読む方式にしている
// （地図画面・Shape Editor も同じ）。忘れるとタイルの配置が崩れた地図が出る。
import "leaflet/dist/leaflet.css";
import L from "leaflet";
import { useEffect, useMemo, useRef, useState } from "react";
import { LeafletMap, useMap, useMapEvents } from "../../lib/leafletMap";

import { QueryError } from "../../components/QueryError";
import { escapeHtml } from "../../lib/escapeHtml";
import { loadLastLocation, saveLastLocation } from "../../lib/lastLocation";
import { JAPAN_CENTER, JAPAN_ZOOM } from "../map/mapConfig";
import { MapTileLayer, TileErrorNotice } from "../map/MapTileLayer";
import { useTileLoadState } from "../map/useTileLoadState";
import { distanceM, featuresToPoints } from "../map/mapPoints";
import type { Bounds } from "../map/useGeoData";
import { useDatasetBounds, useGeoStops } from "../map/useGeoData";

/**
 * 座標を地図から選ぶダイアログ（要件19 / UI 設計 7章）。
 *
 * **数字を打つのは位置の指定に向かない。** `36.695123` と `36.965123` の
 * 違いは読んでも気付けず、桁を 1 つ間違えた停留所は地図で見るまで分からない。
 * 逆に地図なら「道路のこちら側」まで決められる。
 *
 * 表の行編集の中から開くので、**サーバへは書かない。** 選んだ値は行の入力欄へ
 * 戻すだけで、保存は表の側で行う（地図画面の下書き保存とは別の作法）。
 *
 * 初期表示は**前回選んだ位置を覚える**（`lib/lastLocation.ts`）。停留所は 1 つ
 * ずつ作るものではなく、同じ町を続けて編集する間に同じ拡大操作を繰り返させない。
 *
 * 周りの停留所を薄く描く。**位置を決めるのに必要な情報は「地図の絵」ではなく
 * 「他の停留所との関係」**である（上り側の標柱はどこか、隣の停留所とどちらが
 * 手前か）。白地図に 1 点だけ置かせると、対になる標柱を同じ場所に重ねてしまう。
 */

const PRECISION = 6;

/** 6 桁（約 11cm）で丸める。入力欄に 15 桁の小数を入れない。 */
function round(value: number): number {
  return Math.round(value * 10 ** PRECISION) / 10 ** PRECISION;
}

export interface LatLon {
  lat: number;
  lon: number;
}

interface Props {
  open: boolean;
  datasetId: number;
  /** 編集中の行の現在値。未入力なら null。 */
  current: LatLon | null;
  /**
   * 現在値が無いときに最初に見せる場所（親に選んだ停留所の位置など）。
   *
   * **新しい標柱を作るときに効く。** 「駅前」の下に 2 本目の標柱を作るのに
   * 市域全体から始めさせると、毎回同じ場所まで拡大させることになる。
   */
  initialCenter?: LatLon | null;
  /** 編集中の行の名前（見出しに出す）。 */
  label: string;
  /** 自分自身を候補から外すための pk（新規行では null）。 */
  excludePk: number | null;
  onPick: (value: LatLon) => void;
  onCancel: () => void;
}

export function LocationPickerDialog({
  open,
  datasetId,
  current,
  initialCenter = null,
  label,
  excludePk,
  onPick,
  onCancel,
}: Props) {
  const tileState = useTileLoadState();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [picked, setPicked] = useState<LatLon | null>(current);
  const [bounds, setBounds] = useState<Bounds | null>(null);
  // 確定したときの縮尺を覚えるために持つ（位置だけ戻しても広域では意味がない）
  const [zoom, setZoom] = useState<number | null>(null);
  const remembered = useMemo(() => loadLastLocation(datasetId), [datasetId]);

  const datasetBounds = useDatasetBounds(datasetId);
  const stopsQuery = useGeoStops(datasetId, bounds, {}, open && bounds !== null);

  // 開くたびに現在値へ戻す。前回選んだ位置が残っていると、別の行を編集して
  // いるのに前の停留所の座標を掴まされる
  useEffect(() => {
    if (open) setPicked(current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    else if (!open && dialog.open) dialog.close();
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const handleClose = () => {
      if (open) onCancel();
    };
    dialog.addEventListener("close", handleClose);
    return () => dialog.removeEventListener("close", handleClose);
  }, [open, onCancel]);

  /**
   * 初期表示。**具体的なものから順に**落とす。
   *
   *   1. その行の現在値 … いま編集している停留所そのもの
   *   2. 親に選んだ停留所 … 「駅前」の下の 2 本目を作る場面
   *   3. 前回選んだ位置   … 続けて停留所を作る場面（縮尺も戻す）
   *   4. Dataset 全体 → 日本全体
   *
   * 2 を 3 より先にするのは、親を選んでいるならその位置のほうが**この行に
   * ついての情報**だからである（前回の位置は別の停留所の話でしかない）。
   */
  const initial = useMemo(() => {
    if (current) return { center: [current.lat, current.lon] as [number, number], zoom: 17 };
    if (initialCenter) {
      return { center: [initialCenter.lat, initialCenter.lon] as [number, number], zoom: 17 };
    }
    if (remembered) {
      return {
        center: [remembered.lat, remembered.lon] as [number, number],
        zoom: remembered.zoom,
      };
    }
    const box = datasetBounds.data?.bounds;
    if (box) {
      return {
        center: [(box.min_lat + box.max_lat) / 2, (box.min_lon + box.max_lon) / 2] as [
          number,
          number,
        ],
        // 既存の停留所の付近から始める。1 点も無い Dataset では日本全体
        zoom: 14,
      };
    }
    return { center: JAPAN_CENTER, zoom: JAPAN_ZOOM };
  }, [current, initialCenter, remembered, datasetBounds.data]);

  // 地図は最初の中心しか見ないので、Dataset の範囲が要るときは届くまで待つ
  const initialReady =
    current !== null || initialCenter !== null || remembered !== null || !datasetBounds.isPending;

  const neighbours = useMemo(() => {
    const points = featuresToPoints(stopsQuery.data?.features ?? []);
    return excludePk === null ? points : points.filter((point) => point.pk !== excludePk);
  }, [stopsQuery.data, excludePk]);

  const moved = current && picked ? distanceM(current, picked) : null;

  return (
    <dialog
      ref={dialogRef}
      className="m-auto w-[min(60rem,92vw)] rounded-lg border border-slate-200 bg-white p-0 text-slate-900 backdrop:bg-slate-900/40 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
      aria-labelledby="location-picker-title"
    >
      <h2
        id="location-picker-title"
        className="border-b border-slate-200 px-4 py-3 text-sm font-semibold dark:border-slate-700"
      >
        位置を地図から選ぶ
        {label && <span className="ml-2 font-normal text-slate-500">{label}</span>}
      </h2>

      <div className="px-4 py-3">
        <p className="mb-2 text-xs text-slate-500 dark:text-slate-400">
          地図をクリックすると位置が決まります。印はドラッグでも動かせます。
          <strong className="ml-1 text-slate-700 dark:text-slate-300">
            この場では保存しません
          </strong>
          （表の側で保存します）。
        </p>

        <div className="relative h-[55vh] overflow-hidden rounded border border-slate-200 dark:border-slate-800">
          {open && !initialReady && (
            <p role="status" className="p-3 text-xs text-slate-500 dark:text-slate-400">
              地図を準備しています…
            </p>
          )}
          {open && initialReady && (
            <LeafletMap
              center={initial.center}
              zoom={initial.zoom}
              preferCanvas
              className="h-full w-full"
            >
              <MapTileLayer state={tileState} />
              {/* `<dialog>` は開くまで大きさが 0 なので、開いた直後に測り直す */}
              <SizeFix />
              <BoundsWatcher
                onChange={(next, nextZoom) => {
                  setBounds(next);
                  setZoom(nextZoom);
                }}
              />
              <NeighbourLayer points={neighbours} />
              <PickedMarker value={picked} onPick={(value) => setPicked(round2(value))} />
            </LeafletMap>
          )}
          {tileState.failed && <TileErrorNotice onRetry={tileState.retry} compact />}
        </div>

        {stopsQuery.isError && (
          <div className="mt-2">
            <QueryError
              message="周辺の停留所を取得できませんでした。位置の指定は続けられます。"
              error={stopsQuery.error}
              onRetry={() => void stopsQuery.refetch()}
              compact
            />
          </div>
        )}

        <dl className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-xs">
          <div>
            <dt className="inline text-slate-500 dark:text-slate-400">選んだ位置: </dt>
            <dd className="inline font-medium tabular-nums">
              {picked
                ? `${picked.lat.toFixed(PRECISION)}, ${picked.lon.toFixed(PRECISION)}`
                : "（未指定）"}
            </dd>
          </div>
          {current && (
            <div>
              <dt className="inline text-slate-500 dark:text-slate-400">今の値: </dt>
              <dd className="inline tabular-nums">
                {current.lat.toFixed(PRECISION)}, {current.lon.toFixed(PRECISION)}
              </dd>
            </div>
          )}
          {/* **どれだけ動かしたかを数字で出す。** 数 m と数 km を地図の
              見た目だけで見分けるのは難しい（押し間違いに気付けるように） */}
          {moved !== null && moved >= 1 && (
            <div>
              <dt className="inline text-slate-500 dark:text-slate-400">移動: </dt>
              <dd className="inline tabular-nums">
                {moved >= 1000 ? `${(moved / 1000).toFixed(2)} km` : `${Math.round(moved)} m`}
              </dd>
            </div>
          )}
          {stopsQuery.data?.truncated && (
            <div className="text-amber-700 dark:text-amber-400">
              周辺の停留所は上限まで表示しています（すべてではありません）
            </div>
          )}
        </dl>
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-slate-200 px-4 py-3 dark:border-slate-700">
        {picked === null && (
          <p className="mr-auto text-xs text-slate-500 dark:text-slate-400">
            地図をクリックして位置を指定してください。
          </p>
        )}
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 dark:border-slate-600 dark:hover:bg-slate-800"
        >
          取消
        </button>
        <button
          type="button"
          onClick={() => {
            if (picked === null) return;
            // **確定したものだけ覚える。** 地図を眺めただけの位置を覚えると、
            // 次に開いたときの場所が「選んだ覚えのない場所」になる
            saveLastLocation(datasetId, { ...picked, zoom: zoom ?? 17 });
            onPick(picked);
          }}
          disabled={picked === null}
          className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
        >
          この位置にする
        </button>
      </div>
    </dialog>
  );
}

function round2(value: LatLon): LatLon {
  return { lat: round(value.lat), lon: round(value.lon) };
}

/** 開いた直後に地図の大きさを測り直す（`<dialog>` の中では 0 で初期化される）。 */
function SizeFix() {
  const map = useMap();
  useEffect(() => {
    const id = requestAnimationFrame(() => map.invalidateSize());
    return () => cancelAnimationFrame(id);
  }, [map]);
  return null;
}

function BoundsWatcher({ onChange }: { onChange: (bounds: Bounds, zoom: number) => void }) {
  const report = (map: L.Map) => {
    const box = map.getBounds();
    onChange(
      {
        minLon: box.getWest(),
        minLat: box.getSouth(),
        maxLon: box.getEast(),
        maxLat: box.getNorth(),
      },
      map.getZoom(),
    );
  };

  const map = useMapEvents({ moveend: () => report(map), zoomend: () => report(map) });
  useEffect(() => {
    report(map);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map]);
  return null;
}

/**
 * 周辺の停留所（選べない参考表示）。
 *
 * canvas の `circleMarker` で描く。DOM のマーカーを作らないのは地図画面と
 * 同じ理由である（設計書 C-4）。
 */
function NeighbourLayer({
  points,
}: {
  points: { pk: number; stopId: string; stopName: string; lat: number; lon: number }[];
}) {
  const map = useMap();

  useEffect(() => {
    const layer = L.layerGroup().addTo(map);
    for (const point of points) {
      L.circleMarker([point.lat, point.lon], {
        radius: 4,
        weight: 1,
        color: "#64748b",
        fillColor: "#94a3b8",
        fillOpacity: 0.7,
        // 参考表示なのでクリックを奪わない（クリックは位置の指定に使う）
        interactive: false,
      })
        .bindTooltip(escapeHtml(point.stopName || point.stopId), { direction: "top" })
        .addTo(layer);
    }
    return () => {
      layer.remove();
    };
  }, [map, points]);

  return null;
}

/** 選んだ位置の印。地図のクリックとドラッグの両方で動かせる。 */
function PickedMarker({
  value,
  onPick,
}: {
  value: LatLon | null;
  onPick: (value: LatLon) => void;
}) {
  const map = useMapEvents({
    click: (event) => onPick({ lat: event.latlng.lat, lon: event.latlng.lng }),
  });
  const markerRef = useRef<L.Marker | null>(null);

  useEffect(() => {
    if (value === null) {
      markerRef.current?.remove();
      markerRef.current = null;
      return;
    }

    if (markerRef.current === null) {
      const marker = L.marker([value.lat, value.lon], {
        draggable: true,
        // 地図画面と同じ理由で既定を切る。focus で `panInside` が走ると
        // 地図がカーソルの下から動き、ドラッグが成立しない
        autoPanOnFocus: false,
        keyboard: false,
        // 既定アイコンの画像を読ませない（バンドルの画像パス問題を避ける）
        icon: L.divIcon({
          className: "gtfs-location-pick",
          html:
            '<span class="block h-7 w-7 cursor-grab rounded-full border-2 ' +
            'border-white bg-sky-700 ring-2 ring-slate-900 active:cursor-grabbing"></span>',
          iconSize: [28, 28],
          iconAnchor: [14, 14],
        }),
      }).addTo(map);
      marker.on("dragend", () => {
        const position = marker.getLatLng();
        onPick({ lat: position.lat, lon: position.lng });
      });
      markerRef.current = marker;
    } else {
      markerRef.current.setLatLng([value.lat, value.lon]);
    }
  }, [map, value, onPick]);

  useEffect(() => {
    return () => {
      markerRef.current?.remove();
      markerRef.current = null;
    };
  }, []);

  return null;
}

export default LocationPickerDialog;
