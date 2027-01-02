import L from "leaflet";
import { useEffect, useMemo, useRef } from "react";
import { useMap, useMapEvents } from "../../lib/leafletMap";

import { nearestPointIndex, nearestSegment } from "./shapeDraft";
import type { DraftPoint } from "./shapeDraft";

/**
 * 形状編集レイヤ（UI 設計 8章 / 設計書 C-4）。
 *
 * **頂点を DOM マーカーで描かない。** 1 本の Shape が数千点になることがあり、
 * `L.Marker` を全点に置くと地図が操作できなくなる。頂点は Canvas 上の
 * `circleMarker` で描く。
 *
 * その制約の下で「**押したらそのまま動かせる**」操作感を出すため、
 * ドラッグを Leaflet のマーカー機能に任せず自分で実装している。
 *
 *   1. `mousedown` の位置から**最も近い頂点を当たり判定で探す**
 *   2. 見つかったら地図のパンを止め、その点だけを追従表示する（下書きは変えない）
 *   3. `mouseup` で **1 手だけ**履歴に積む（ドラッグ中に積むと Undo が使えない）
 *
 * これで DOM マーカーは 0 個のまま、点数に関係なくワンクリックで動かせる。
 * 選択中の点にハンドル（白い丸）も置いてあるのは、細い点を確実に掴みたい場合と
 * タッチ操作のためである。
 *
 * 参照点（元の形状）を薄く残すのは、編集で形が変わったことを見比べられる
 * ようにするためである。
 */

export type EditMode = "select" | "append" | "insert" | "delete" | "route";

/** 当たり判定の半径（px）。指やマウスのぶれを吸収する。 */
const HIT_RADIUS_PX = 12;

interface ShapeEditLayerProps {
  points: DraftPoint[];
  /** 元の点列。編集前の形を薄い線で残す。 */
  reference: DraftPoint[];
  selected: number | null;
  mode: EditMode;
  onSelect: (index: number | null) => void;
  onMove: (index: number, lat: number, lon: number) => void;
  onAppend: (lat: number, lon: number) => void;
  onInsert: (afterIndex: number, lat: number, lon: number) => void;
  onRemove: (index: number) => void;
  /**
   * 「経路」モードで選んだ点（複数）。**単一選択（`selected`）とは別に持つ。**
   * 経路探索の経由地に使うだけの一時的な選択であり、Undo/Redo の対象になる
   * 編集操作ではないため。
   */
  routeSelection: Set<number>;
  onToggleRouteSelect: (index: number) => void;
  /**
   * 停留所を選ぶモードのときは false。形状の線と点は見せるが、
   * クリック・ドラッグ・頂点の選択は受け付けない（停留所のクリックを遮らない）。
   */
  interactive?: boolean;
}

/** 下書きが空でも編集を始められるよう、線が引けない場合も落ちないこと。 */
function toLatLngs(points: DraftPoint[]): [number, number][] {
  return points.map((point) => [point.lat, point.lon]);
}

export function ShapeEditLayer({
  points,
  reference,
  selected,
  mode,
  onSelect,
  onMove,
  onAppend,
  onInsert,
  onRemove,
  routeSelection,
  onToggleRouteSelect,
  interactive = true,
}: ShapeEditLayerProps) {
  const map = useMap();
  const renderer = useMemo(() => L.canvas({ padding: 0.3 }), []);
  // ドラッグ中はクリック系の処理を止める（動かした後に選択が外れるのを防ぐ）
  const dragging = useRef(false);

  // --- 地図クリック（モードごとの意味が変わる）------------------------------
  useMapEvents({
    click: (event) => {
      if (!interactive || dragging.current) return;
      const { lat, lng } = event.latlng;
      if (mode === "append") {
        onAppend(lat, lng);
      } else if (mode === "insert" && points.length >= 2) {
        onInsert(nearestSegment(points, lat, lng), lat, lng);
      } else if (mode === "delete" && points.length > 0) {
        // **正確に頂点を押させない。** 頂点は当たり判定の小さい Canvas 描画
        // なので、地図上のどこを押しても一番近い頂点を消す
        // （頂点そのものを押した場合は marker の click ハンドラが先に拾う）
        onRemove(nearestPointIndex(points, lat, lng));
      } else if (mode === "select") {
        // **何もない場所のクリックは選択解除だけ。**
        // ここで選択中の点を動かすと、地図を掴んだだけで形が変わってしまう
        onSelect(null);
      }
    },
  });

  // --- 編集前の形（薄い線）--------------------------------------------------
  useEffect(() => {
    if (reference.length < 2) return;
    const line = L.polyline(toLatLngs(reference), {
      renderer,
      color: "#94a3b8",
      weight: 6,
      opacity: 0.35,
      dashArray: "6 6",
      interactive: false,
    }).addTo(map);
    return () => {
      line.remove();
    };
  }, [reference, map, renderer]);

  // --- 下書きの線と頂点 -----------------------------------------------------
  useEffect(() => {
    const layers: L.Layer[] = [];

    if (points.length >= 2) {
      layers.push(
        L.polyline(toLatLngs(points), {
          renderer,
          color: "#dc2626",
          weight: 3,
          opacity: 0.9,
          interactive: false,
        }),
      );
    }

    points.forEach((point, index) => {
      const isEnd = index === 0 || index === points.length - 1;
      // **「経路」モードでは選んだ点を青で示す。** 単一選択（黒）・始終点
      // （橙）とは別の意味を持つ選択なので、色を分けて混同を防ぐ
      const routePicked = mode === "route" && routeSelection.has(index);
      const marker = L.circleMarker([point.lat, point.lon], {
        renderer,
        radius: routePicked ? 8 : index === selected ? 8 : isEnd ? 6 : 4,
        weight: routePicked ? 3 : index === selected ? 3 : 1,
        color: routePicked
          ? "#1d4ed8"
          : index === selected
            ? "#0f172a"
            : "#b91c1c",
        fillColor: routePicked ? "#3b82f6" : isEnd ? "#f59e0b" : "#ef4444",
        fillOpacity: 1,
        interactive,
      });
      if (interactive) {
        marker.on("click", (event) => {
          // 頂点のクリックを地図のクリックとして扱わせない
          L.DomEvent.stopPropagation(event);
          if (dragging.current) return;
          if (mode === "delete") onRemove(index);
          else if (mode === "route") onToggleRouteSelect(index);
          else onSelect(index);
        });
        // **掴めることをカーソルで示す。** 見た目が同じだと押せると思われない
        marker.on("mouseover", () => {
          if (mode === "select" && !dragging.current) {
            map.getContainer().style.cursor = "grab";
          }
        });
        marker.on("mouseout", () => {
          if (!dragging.current) {
            map.getContainer().style.cursor =
              mode === "select" ? "" : "crosshair";
          }
        });
        marker.bindTooltip(
          `#${index + 1}${index === 0 ? "（始点）" : index === points.length - 1 ? "（終点）" : ""}` +
            (routePicked ? "・経路の経由地" : ""),
          { direction: "top" },
        );
      }
      layers.push(marker);
    });

    const group = L.layerGroup(layers).addTo(map);
    return () => {
      group.remove();
    };
  }, [
    points,
    selected,
    mode,
    map,
    renderer,
    onSelect,
    onRemove,
    routeSelection,
    onToggleRouteSelect,
    interactive,
  ]);

  // --- ワンクリックで掴んで動かす（canvas の点を直接ドラッグ）----------------
  useEffect(() => {
    if (!interactive || mode !== "select") return;

    const container = map.getContainer();
    let index: number | null = null;
    let position: L.LatLng | null = null;
    let preview: L.LayerGroup | null = null;

    /** 押した位置に最も近い頂点。**線ではなく点を掴む。** */
    const findVertex = (at: L.Point): number | null => {
      let found: number | null = null;
      let nearest = HIT_RADIUS_PX;
      points.forEach((point, candidate) => {
        const projected = map.latLngToContainerPoint([point.lat, point.lon]);
        const distance = projected.distanceTo(at);
        if (distance <= nearest) {
          found = candidate;
          nearest = distance;
        }
      });
      return found;
    };

    /**
     * ドラッグ中の見た目。
     *
     * **下書き（React の状態）は触らない。** 1 回のドラッグで何十回も
     * 状態を更新すると履歴が埋まり、Undo が 1 手で戻せなくなる。
     */
    const drawPreview = (at: L.LatLng, target: number) => {
      const neighbours: [number, number][] = [];
      const before = points[target - 1];
      const after = points[target + 1];
      if (before) neighbours.push([before.lat, before.lon]);
      neighbours.push([at.lat, at.lng]);
      if (after) neighbours.push([after.lat, after.lon]);

      if (preview === null) {
        preview = L.layerGroup([
          L.polyline(neighbours, {
            renderer,
            color: "#0f172a",
            weight: 2,
            dashArray: "4 4",
            interactive: false,
          }),
          L.circleMarker(at, {
            renderer,
            radius: 8,
            color: "#0f172a",
            weight: 3,
            fillColor: "#fff",
            fillOpacity: 1,
            interactive: false,
          }),
        ]).addTo(map);
        return;
      }

      const layers = preview.getLayers();
      (layers[0] as L.Polyline).setLatLngs(neighbours);
      (layers[1] as L.CircleMarker).setLatLng(at);
    };

    const finish = () => {
      preview?.remove();
      preview = null;
      map.dragging.enable();
      container.style.cursor = "";
      // click イベントは mouseup の後に来るので、ここでは解除しない
      window.setTimeout(() => {
        dragging.current = false;
      }, 0);
      index = null;
      position = null;
    };

    const onDown = (event: L.LeafletMouseEvent) => {
      const target = findVertex(event.containerPoint);
      if (target === null) return;

      index = target;
      position = event.latlng;
      dragging.current = true;
      onSelect(target);
      // **地図のパンを止める。** 止めないと点と地図が一緒に動く
      map.dragging.disable();
      container.style.cursor = "grabbing";
      L.DomEvent.preventDefault(event.originalEvent);
      drawPreview(event.latlng, target);
    };

    const onMouseMove = (event: L.LeafletMouseEvent) => {
      if (index === null) return;
      position = event.latlng;
      drawPreview(event.latlng, index);
    };

    /** 地図の外で指を離しても終わらせる（掴んだままにしない）。 */
    const onWindowUp = () => {
      if (index === null) return;
      const target = index;
      const at = position;
      finish();
      if (at) onMove(target, at.lat, at.lng);
    };

    map.on("mousedown", onDown);
    map.on("mousemove", onMouseMove);
    window.addEventListener("mouseup", onWindowUp);

    return () => {
      map.off("mousedown", onDown);
      map.off("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onWindowUp);
      if (index !== null) finish();
    };
  }, [interactive, mode, points, map, renderer, onSelect, onMove]);

  // --- 選択中の点にはハンドルも置く（細い点を確実に掴む / タッチ操作）--------
  const handleRef = useRef<L.Marker | null>(null);

  useEffect(() => {
    handleRef.current?.remove();
    handleRef.current = null;

    if (!interactive || selected === null || mode !== "select") return;
    const point = points[selected];
    if (point === undefined) return;

    const handle = L.marker([point.lat, point.lon], {
      draggable: true,
      /**
       * **この 2 つを切るのが要点。**
       *
       * Leaflet 1.9 の Marker は `autoPanOnFocus: true` が既定で、`keyboard: true`
       * が icon に `tabindex="0"` を付ける。つまりハンドルを掴もうとして
       * mousedown した瞬間に focus が入り、`map.panInside()` が走って**地図が
       * カーソルの下から動く**。掴んだつもりの場所に点が無くなるため、
       * 「動かそうとすると画面がスクロールして編集できない」状態になる。
       *
       * キーボードでの座標編集は選択中の点の数値入力（`SelectedVertex`）で
       * 行えるので、ここで focus を受け取る必要はない（`shape_points` の表は
       * 派生データが追従しないため編集を塞いでいる）。
       */
      autoPanOnFocus: false,
      keyboard: false,
      // 既定アイコンの画像を読ませない（バンドルの画像パス問題を避ける）
      icon: L.divIcon({
        className: "gtfs-vertex-handle",
        html:
          '<span class="block h-4 w-4 cursor-grab rounded-full border-2 ' +
          'border-[var(--ui-border)] bg-[var(--ui-surface)] shadow active:cursor-grabbing"></span>',
        iconSize: [16, 16],
        iconAnchor: [8, 8],
      }),
    }).addTo(map);

    handle.on("dragstart", () => {
      dragging.current = true;
    });
    handle.on("dragend", () => {
      const next = handle.getLatLng();
      window.setTimeout(() => {
        dragging.current = false;
      }, 0);
      onMove(selected, next.lat, next.lng);
    });

    handleRef.current = handle;
    return () => {
      handle.remove();
    };
  }, [interactive, selected, points, mode, map, onMove]);

  // --- カーソルでモードを示す ------------------------------------------------
  useEffect(() => {
    const container = map.getContainer();
    container.style.cursor = !interactive
      ? ""
      : mode === "select"
        ? ""
        : "crosshair";
    return () => {
      container.style.cursor = "";
    };
  }, [interactive, mode, map]);

  // --- 削除モードでは地図のダブルクリックズームを止める ----------------------
  // 続けて何点も消すと、間隔の短い2クリックがブラウザにダブルクリックとして
  // 拾われ、削除自体は正しく実行されても地図が意図せずズームしてしまう。
  useEffect(() => {
    if (!interactive || mode !== "delete") return;
    map.doubleClickZoom.disable();
    return () => {
      map.doubleClickZoom.enable();
    };
  }, [interactive, mode, map]);

  return null;
}
