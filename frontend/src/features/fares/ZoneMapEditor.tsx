import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import { api } from "../../api/client";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { escapeHtml } from "../../lib/escapeHtml";
import { TileErrorNotice } from "../map/MapTileLayer";
import { tileConfig } from "../map/mapConfig";
import { useTileLoadState } from "../map/useTileLoadState";
import { zoneColor } from "./zoneColor";

/**
 * 地図でゾーンを編集する（UI 設計 13-2）。
 *
 * **ゾーンは「この一帯」であって「この行」ではない。** 表で 1 停留所ずつ
 * `zone_id` を打つ作業は、地図の上では「この辺りをまとめて A」で済む。
 * 路線を選んで、その路線の停留所だけを出す（全 6,000 停留所から探させない）。
 *
 * 選び方は 2 つ用意する。**どちらも実際の作業の形である。**
 *
 *   - 個別: マーカーを押して選ぶ / 外す
 *   - 範囲: 「ここから」「ここまで」を押すと、その間の停留所をまとめて選ぶ
 *     （ゾーンは路線に沿って連続することが多い）
 *
 * ゾーンの色は名前から決める（同じ名前は常に同じ色）。凡例を出す。
 */
interface RouteMap {
  route: { pk: number; route_id: string; name?: string };
  shapes: { shape_id: string; geojson: string }[];
}

/** 停車順の停留所（`fares/zones/route-stops` の 1 件）。 */
interface ZoneAssignResult {
  zone_id: string | null;
  updated: number;
  replaced: {
    stop_id: string;
    stop_name: string | null;
    zone_id: string;
    new_zone_id: string | null;
  }[];
}

interface ZoneAssignPlan {
  zoneId: string | null;
  stopPks: number[];
  updated: number;
  replaced: ZoneAssignResult["replaced"];
}

export interface RouteStop {
  pk: number;
  stop_id: string;
  stop_name: string;
  zone_id: string | null;
  /**
   * `zone_id` の表示名。
   *
   * **`zone_id` を画面に出しても分からない。** 停留所ごとのゾーン方式では
   * `zone_id` = 停留所コードなので、`101_04` ではなく「黒部宇奈月温泉駅」を出す。
   * 一致しなければ `zone_id` と同じ値になる（利用者が付けた任意の名前）。
   */
  zone_label: string | null;
  stop_lat: number | null;
  stop_lon: number | null;
  sequence: number;
}

export function ZoneMapEditor({
  datasetId,
  routePk,
  stops,
  selected,
  onSelectedChange,
  editable,
  showIds,
  onChanged,
}: {
  datasetId: number;
  routePk: number;
  /**
   * その路線の停留所（**停車順**）。
   *
   * **並びと選択は親が持つ。** 地図と一覧で同じ選択・同じ順序を使うため
   * （別々に持つと、地図で選んで一覧へ切り替えたときに選択が消える）。
   */
  stops: RouteStop[];
  selected: Set<number>;
  onSelectedChange: (next: Set<number>) => void;
  editable: boolean;
  /** 名称のうしろに ID を添えるか（主に出すのは名称）。 */
  showIds: boolean;
  onChanged: () => void;
}) {
  const toast = useToast();
  const queryClient = useQueryClient();

  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);
  const tileLayerRef = useRef<L.TileLayer | null>(null);
  const tileState = useTileLoadState();

  const [rangeStart, setRangeStart] = useState<number | null>(null);
  const [zoneInput, setZoneInput] = useState("");
  const [assignPlan, setAssignPlan] = useState<ZoneAssignPlan | null>(null);
  const fittedKeyRef = useRef<string | null>(null);

  // 選択が変わったら古い試算を持ち越さない（別の停留所ぶんの確認を承認させない）
  useEffect(() => {
    setAssignPlan(null);
  }, [selected]);

  const data = useQuery({
    queryKey: ["dataset", datasetId, "routeMap", routePk],
    queryFn: () => api.get<RouteMap>(`/api/datasets/${datasetId}/routes/${routePk}/map`),
  });

  /**
   * 停留所の見出し。
   *
   * **主に出すのは名称。** ゾーンを決める作業では「西町」「市役所前」で選ぶ。
   * 名前が無い行だけ ID を出す（空欄にしない）。
   */
  const labelOf = useCallback(
    (stop: RouteStop): string => {
      const name = stop.stop_name;
      const id = stop.stop_id;
      if (!name) return id;
      return showIds ? `${name}（${id}）` : name;
    },
    // **地図の吹き出しも切り替えに追従させる。** 依存に入れないと、チェックを
    // 入れても描き直されず、一覧だけ ID が付く（同じ画面で見え方がずれる）
    [showIds],
  );
  /**
   * ゾーンの一覧（キーは `zone_id`、表示は `zone_label`）。
   *
   * **色分け・絞り込みは `zone_id` で行い、人に見せるのは `label` だけ。**
   * `zone_id` が停留所コードのままだと凡例が「101_04・102_04・…」になり、
   * どのゾーンがどれかを覚えられない。
   */
  const zones = useMemo(() => {
    const found = new Map<string, { label: string; count: number }>();
    for (const stop of stops) {
      if (!stop.zone_id) continue;
      const label = stop.zone_label ?? stop.zone_id;
      const entry = found.get(stop.zone_id);
      if (entry) entry.count += 1;
      else found.set(stop.zone_id, { label, count: 1 });
    }
    return [...found.entries()].sort((a, b) => a[1].label.localeCompare(b[1].label));
  }, [stops]);

  const previewAssign = useMutation({
    mutationFn: (payload: { zone_id: string | null; stop_pks: number[] }) =>
      api.put<ZoneAssignResult>(`/api/datasets/${datasetId}/fares/zones/assign`, {
        ...payload,
        dry_run: true,
      }),
    onError: (error) => toast.showError(error),
  });

  const assign = useMutation({
    mutationFn: (payload: { zone_id: string | null; stop_pks: number[] }) =>
      api.put<ZoneAssignResult>(`/api/datasets/${datasetId}/fares/zones/assign`, payload),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      onSelectedChange(new Set());
      setRangeStart(null);
      setAssignPlan(null);
      onChanged();
      toast.showSuccess(
        result.zone_id
          ? `${result.updated} 停留所を ${result.zone_id} にしました`
          : `${result.updated} 停留所のゾーンを外しました`,
      );
    },
    onError: (error) => toast.showError(error),
  });

  /**
   * ゾーン割り当てを申請する。上書きが無ければそのまま確定し、
   * 別のゾーンから上書きする停留所があれば変更前後を見せて確認する（要件16）。
   */
  const requestAssign = (zoneId: string | null) => {
    const stopPks = [...selected];
    previewAssign.mutate(
      { zone_id: zoneId, stop_pks: stopPks },
      {
        onSuccess: (result) => {
          if (result.replaced.length === 0) {
            assign.mutate({ zone_id: zoneId, stop_pks: stopPks });
            return;
          }
          setAssignPlan({
            zoneId,
            stopPks,
            updated: result.updated,
            replaced: result.replaced,
          });
        },
      },
    );
  };

  // --- 地図を作る ------------------------------------------------------------
  useEffect(() => {
    if (mapRef.current || containerRef.current === null) return;
    const map = L.map(containerRef.current, { center: [36.7, 137.2], zoom: 12 });
    layerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;

    return () => {
      map.remove();
      mapRef.current = null;
      layerRef.current = null;
      tileLayerRef.current = null;
    };
  }, []);

  // タイルは共通設定を使い、失敗時は再試行で貼り直す（他画面と同じ挙動）
  useEffect(() => {
    const map = mapRef.current;
    if (map === null) return;
    const tileLayer = L.tileLayer(tileConfig.url, {
      attribution: tileConfig.attribution,
      maxZoom: tileConfig.maxZoom,
    });
    tileLayer.on("tileerror", tileState.markFailed);
    tileLayer.on("tileload", tileState.clearFailed);
    tileLayer.addTo(map);
    tileLayerRef.current = tileLayer;

    return () => {
      if (mapRef.current !== null && map.hasLayer(tileLayer)) map.removeLayer(tileLayer);
      if (tileLayerRef.current === tileLayer) tileLayerRef.current = null;
    };
  }, [tileState.attempt, tileState.markFailed, tileState.clearFailed]);

  // --- 描き直す --------------------------------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    const layer = layerRef.current;
    if (!map || !layer || !data.data) return;

    layer.clearLayers();

    for (const shape of data.data.shapes) {
      try {
        const geometry = JSON.parse(shape.geojson) as GeoJSON.Geometry;
        L.geoJSON(geometry, { style: { color: "#64748b", weight: 3, opacity: 0.6 } }).addTo(layer);
      } catch {
        // 形状が読めなくても停留所は出す（地図全体を落とさない）
      }
    }

    const bounds: [number, number][] = [];
    for (const stop of stops) {
      const lat = stop.stop_lat;
      const lon = stop.stop_lon;
      // 座標が無い停留所は地図に出せない（一覧側で扱う）
      if (lat === null || lon === null) continue;
      bounds.push([lat, lon]);
      const isSelected = selected.has(stop.pk);
      const isRangeStart = rangeStart === stop.pk;

      const marker = L.circleMarker([lat, lon], {
        radius: isSelected ? 9 : 7,
        color: isRangeStart ? "#0f172a" : isSelected ? "#0f172a" : "#ffffff",
        weight: isSelected || isRangeStart ? 3 : 1.5,
        fillColor: zoneColor(stop.zone_id),
        fillOpacity: 0.9,
      });

      // **停車順を出す。** ゾーンは路線に沿って連続するので、順番が手がかりになる
      marker.bindTooltip(
        `${escapeHtml(String(stop.sequence))}. ${escapeHtml(labelOf(stop))}<br>${escapeHtml(
          stop.zone_label ?? "（ゾーン未設定）",
        )}`,
      );
      marker.on("click", () => {
        const next = new Set(selected);
        if (next.has(stop.pk)) next.delete(stop.pk);
        else next.add(stop.pk);
        onSelectedChange(next);
      });
      marker.addTo(layer);
    }

    // 選択のたびに拡大率が戻らないよう、停留所の顔ぶれが変わったときだけ寄せる。
    const fitKey = `${routePk}:${stops
      .map((stop) => `${stop.pk}:${stop.stop_lat}:${stop.stop_lon}`)
      .join(",")}`;
    if (bounds.length > 0 && fittedKeyRef.current !== fitKey) {
      fittedKeyRef.current = fitKey;
      map.fitBounds(L.latLngBounds(bounds).pad(0.1));
    }
  }, [data.data, stops, selected, rangeStart, labelOf, onSelectedChange, routePk]);

  /**
   * 「ここから」「ここまで」で範囲を選ぶ。
   *
   * **停留所の並び（地図データの順）で挟む。** ゾーンは路線に沿って連続する
   * ことが多く、1 つずつ押させると 20 回のクリックになる。
   */
  const selectRange = (endPk: number) => {
    if (rangeStart === null) return;
    const order = stops.map((stop) => stop.pk);
    const from = order.indexOf(rangeStart);
    const to = order.indexOf(endPk);
    if (from < 0 || to < 0) return;
    const [start, end] = from <= to ? [from, to] : [to, from];
    onSelectedChange(new Set(order.slice(start, end + 1)));
    setRangeStart(null);
  };

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="text-slate-600 dark:text-slate-300">
          {selected.size > 0 ? `${selected.size} 停留所を選択中` : "マーカーを押して選びます"}
        </span>

        {/* --- 範囲選択 ---------------------------------------------------- */}
        <select
          value={rangeStart ?? ""}
          onChange={(event) =>
            setRangeStart(event.target.value ? Number(event.target.value) : null)
          }
          className="rounded border border-slate-300 px-1 py-0.5 dark:border-slate-700 dark:bg-slate-900"
        >
          <option value="">ここから（範囲選択）</option>
          {stops.map((stop) => (
            <option key={stop.pk} value={stop.pk}>
              {stop.sequence}. {labelOf(stop)}
            </option>
          ))}
        </select>
        <select
          value=""
          disabled={rangeStart === null}
          onChange={(event) => selectRange(Number(event.target.value))}
          className="rounded border border-slate-300 px-1 py-0.5 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900"
        >
          <option value="">ここまで</option>
          {stops.map((stop) => (
            <option key={stop.pk} value={stop.pk}>
              {stop.sequence}. {labelOf(stop)}
            </option>
          ))}
        </select>

        <button
          type="button"
          onClick={() => onSelectedChange(new Set(stops.map((stop) => stop.pk)))}
          className="rounded border border-slate-300 px-2 py-0.5 dark:border-slate-700"
        >
          この路線を全選択
        </button>
        <button
          type="button"
          onClick={() => {
            onSelectedChange(new Set());
            setRangeStart(null);
          }}
          className="rounded border border-slate-300 px-2 py-0.5 dark:border-slate-700"
        >
          選択を解除
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs">
        <input
          value={zoneInput}
          onChange={(event) => setZoneInput(event.target.value)}
          placeholder="ゾーン名（例: A）"
          list="zone-map-options"
          className="w-36 rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
        />
        <datalist id="zone-map-options">
          {/* 候補は表示名を出す。素の zone_id（停留所コード）を打たせない */}
          {zones.map(([, entry]) => (
            <option key={entry.label} value={entry.label} />
          ))}
        </datalist>
        <button
          type="button"
          disabled={
            !editable ||
            selected.size === 0 ||
            !zoneInput.trim() ||
            assign.isPending ||
            previewAssign.isPending
          }
          onClick={() => requestAssign(zoneInput.trim())}
          className="rounded bg-sky-600 px-2 py-1 text-white disabled:opacity-50"
        >
          選択をこのゾーンにする
        </button>
        <button
          type="button"
          disabled={
            !editable || selected.size === 0 || assign.isPending || previewAssign.isPending
          }
          onClick={() => requestAssign(null)}
          className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700"
        >
          ゾーンを外す
        </button>
      </div>

      {/* 上書き前に見せる（要件16）。別の路線の運賃設定を気付かず変えないようにする */}
      {assignPlan && (
        <div className="rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
          <p>
            {assignPlan.updated} 停留所を
            {assignPlan.zoneId ? `${assignPlan.zoneId} に設定` : "未設定に"}します。うち
            <strong> {assignPlan.replaced.length} 件は別のゾーンから上書き</strong>
            されます。
          </p>
          <ul className="mt-1 max-h-40 space-y-0.5 overflow-y-auto">
            {assignPlan.replaced.map((item) => (
              <li key={item.stop_id}>
                {item.stop_name || item.stop_id}（{item.stop_id}）: {item.zone_id} →{" "}
                {item.new_zone_id ?? "（未設定）"}
              </li>
            ))}
          </ul>
          <p className="mt-1">
            これらの停留所は他の路線の運賃計算にも使われている可能性があります
            （GTFS はゾーンを停留所に 1 つしか持てないため、路線をまたいで共有されます）。
          </p>
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              disabled={assign.isPending}
              onClick={() =>
                assign.mutate({ zone_id: assignPlan.zoneId, stop_pks: assignPlan.stopPks })
              }
              className="rounded bg-sky-600 px-2 py-1 text-white disabled:opacity-50"
            >
              {assign.isPending ? "適用中…" : "上書きして適用する"}
            </button>
            <button
              type="button"
              onClick={() => setAssignPlan(null)}
              className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700"
            >
              取消
            </button>
          </div>
        </div>
      )}

      {/* --- 凡例（色だけで分からせない）---------------------------------- */}
      <div className="flex flex-wrap items-center gap-2 text-xs">
        {zones.map(([zoneId, entry]) => (
          <button
            key={zoneId}
            type="button"
            onClick={() =>
              onSelectedChange(
                new Set(stops.filter((stop) => stop.zone_id === zoneId).map((stop) => stop.pk)),
              )
            }
            title={`${entry.label} の停留所を選ぶ`}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-1.5 py-0.5 dark:border-slate-700"
          >
            <span
              aria-hidden
              className="inline-block h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: zoneColor(zoneId) }}
            />
            {entry.label}
            <span className="text-slate-500 dark:text-slate-400">{entry.count}</span>
          </button>
        ))}
        <span className="inline-flex items-center gap-1">
          <span
            aria-hidden
            className="inline-block h-2.5 w-2.5 rounded-full"
            style={{ backgroundColor: zoneColor(null) }}
          />
          未設定
        </span>
      </div>

      <div className="relative w-full">
        <div
          ref={containerRef}
          className="h-[26rem] w-full rounded border border-slate-200 dark:border-slate-800"
        />
        {tileState.failed && <TileErrorNotice onRetry={tileState.retry} compact />}
      </div>

      {data.isPending && (
        <div className="mt-1">
          <BlockSkeleton lines={2} label="地図データを読み込み中…" />
        </div>
      )}
      {stops.every((stop) => stop.stop_lat === null) && stops.length > 0 && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          この路線に座標付きの停留所がありません。停留所の座標を先に設定してください。
        </p>
      )}
    </div>
  );
}
