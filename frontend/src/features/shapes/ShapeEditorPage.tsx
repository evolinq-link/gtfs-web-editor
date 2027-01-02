import "leaflet/dist/leaflet.css";

import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { LeafletMap, useMap } from "../../lib/leafletMap";

import { ApiError } from "../../api/client";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Icon } from "../../components/Icon";
import { SaveModeNotice } from "../../components/SaveModeNotice";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { useDatasetSummary } from "../datasets/useDatasets";
import { JAPAN_CENTER, JAPAN_ZOOM } from "../map/mapConfig";
import { MapBoundsWatcher } from "../map/MapBoundsWatcher";
import { MapTileLayer, TileErrorNotice } from "../map/MapTileLayer";
import { useTileLoadState } from "../map/useTileLoadState";
import { StopsLayer } from "../map/StopsLayer";
import { StopPickerLayer, SelectedStopsLayer } from "../map/StopPickerLayer";
import { featuresToPoints, tripStopsToPoints } from "../map/mapPoints";
import type { StopPoint } from "../map/mapPoints";
import { useDatasetBounds, useGeoStops, useTripMap } from "../map/useGeoData";
import type { Bounds } from "../map/useGeoData";
import { CreateTripFromStopsDialog } from "../trips/CreateTripFromStopsDialog";
import { ShapeEditLayer } from "./ShapeEditLayer";
import type { EditMode } from "./ShapeEditLayer";
import {
  draftLengthM,
  draftReducer,
  fromGeoJson,
  initialDraft,
  isDirty,
  simplifyDraft,
} from "./shapeDraft";
import type { DraftPoint } from "./shapeDraft";
import {
  addStop,
  moveStop,
  moveStopTo,
  removeStopAt,
  selectedStopPks,
} from "./stopSelection";
import {
  useMapMatch,
  useRecalcShapeDist,
  useReplaceShapePoints,
  useRoutePreview,
  useRoutingCapabilities,
  useShapeCandidate,
  useShapePoints,
  useShapeUsage,
} from "./useShapeEditor";
import type { RecalcResult, RouteResult } from "./useShapeEditor";

/**
 * S-08 Shape Editor（UI 設計 8章 / 要件20・21・23）。
 *
 * 画面として守っていることが 3 つある。
 *
 *   1. **保存するまでサーバへ送らない。** 地図上の操作は下書きに積み、
 *      Undo/Redo で戻せる。保存は 1 回の明示的な操作である
 *   2. **共有を隠さない。** この形状を何便が使っているかを最初に出す。
 *      既定の保存方法は「新しい形状を作って対象便だけ差し替える」
 *   3. **経路探索は Preview。** 生成した線は下書きに載るだけで、
 *      保存しなければ何も変わらない（要件22）
 */

/** 初回だけ下書きに合わせて表示範囲を寄せる。以降は利用者の操作を尊重する。 */
function FitToDraft({ points }: { points: DraftPoint[] }) {
  const map = useMap();
  const applied = useRef(false);

  useEffect(() => {
    if (applied.current || points.length === 0) return;
    applied.current = true;
    map.fitBounds(
      points.map((point) => [point.lat, point.lon] as [number, number]),
      { padding: [32, 32] },
    );
  }, [points, map]);

  return null;
}

/**
 * 路線・便を指定したら、その便の停留所へ表示範囲を寄せる。
 *
 * **便を選び直すたびに 1 度だけ寄せる。** `FitToDraft` は下書きの点（保存済み
 * の形状）にしか反応しないため、真新しい空の形状（`?trip_pk=` から開いた
 * 直後）では一度も発火しない。停留所は経路を作る手がかりそのものなので、
 * 便を指定した瞬間に地図へ映しておく。
 */
function FitToTripStops({
  tripPk,
  points,
}: {
  tripPk: number | null;
  points: { lat: number; lon: number }[];
}) {
  const map = useMap();
  const appliedFor = useRef<number | null>(null);

  useEffect(() => {
    if (tripPk === null || points.length === 0) return;
    if (appliedFor.current === tripPk) return;
    appliedFor.current = tripPk;
    map.fitBounds(
      points.map((point) => [point.lat, point.lon] as [number, number]),
      { padding: [32, 32] },
    );
  }, [tripPk, points, map]);

  return null;
}

/**
 * 停留所を選ぶモードに入ったとき、登録済みの停留所全体が見える位置へ寄せる。
 *
 * 形状が空で便にも停車が無いと、地図が日本全体のままになり、停留所が
 * 小さな点の集まりになって選べない。Dataset の外接矩形が届いたら 1 度寄せる。
 */
function FitToStopsBounds({
  request,
  bounds,
}: {
  request: number;
  bounds: Bounds | null;
}) {
  const map = useMap();

  useEffect(() => {
    if (request === 0 || bounds === null) return;
    map.fitBounds(
      [
        [bounds.minLat, bounds.minLon],
        [bounds.maxLat, bounds.maxLon],
      ],
      { padding: [32, 32] },
    );
  }, [request, bounds, map]);

  return null;
}

const MODE_LABELS: Record<EditMode, string> = {
  select: "移動",
  append: "末尾に追加",
  insert: "途中に挿入",
  delete: "削除",
  route: "経路",
};

const MODE_HINTS: Record<EditMode, string> = {
  select:
    "頂点をそのままドラッグして動かします。選ぶと左に緯度経度の入力欄が出ます" +
    "（Delete で削除 / Esc で選択解除 / Ctrl+Z で取り消し）。",
  append: "地図をクリックすると終点の後ろに点を足します。",
  insert: "地図をクリックすると、最も近い線分の途中に点を足します。",
  delete: "地図をクリックすると、最も近い頂点を削除します（正確に頂点を狙う必要はありません）。",
  route:
    "頂点を 2 つ以上クリックして選びます（青色になります）。選んだ点の" +
    "最初から最後までの区間を、左の欄のボタンで道路沿いの経路に置き換えます。",
};

export function ShapeEditorPage() {
  const params = useParams<{ ds: string; pk: string }>();
  const datasetId = Number(params.ds);
  const shapePk = Number(params.pk);
  const tileState = useTileLoadState();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const toast = useToast();

  const summary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canEdit = summary.data?.dataset.permissions.edit_gtfs ?? false;
  const canRoute = summary.data?.dataset.permissions.use_routing ?? false;
  const usage = useShapeUsage(datasetId, shapePk);
  const pointsQuery = useShapePoints(datasetId, shapePk);
  const capabilities = useRoutingCapabilities();

  const [draft, dispatch] = useReducer(draftReducer, initialDraft());
  const [mode, setMode] = useState<EditMode>("select");
  const [tolerance, setTolerance] = useState(5);
  const [costing, setCosting] = useState("bus");
  // **サーバの既定 costing に合わせる（1 度だけ）。** エンジンによって使える
  // costing が違う（例: GraphHopper の無料枠は bus が使えず car のみ）。
  // 決め打ちの "bus" のままだと、サーバ側で ROUTING_COSTING を変えても
  // 画面の初期値が追従せず、使えない costing のまま探索して失敗する
  const defaultCostingApplied = useRef(false);
  useEffect(() => {
    if (defaultCostingApplied.current) return;
    const value = capabilities.data?.default_costing;
    if (!value) return;
    defaultCostingApplied.current = true;
    setCosting(value);
  }, [capabilities.data]);
  // 停留所を重ねて見るための便（経路生成の対象にもなる）
  const [contextTripPk, setContextTripPk] = useState<number | null>(
    searchParams.get("trip_pk") ? Number(searchParams.get("trip_pk")) : null,
  );
  const [saveOpen, setSaveOpen] = useState(false);
  const [recalc, setRecalc] = useState<RecalcResult | null>(null);
  // --- 停留所を地図で選んで便を作る -------------------------------------------
  const [pickStops, setPickStops] = useState(false);
  const [pickedStops, setPickedStops] = useState<StopPoint[]>([]);
  const [mapBounds, setMapBounds] = useState<Bounds | null>(null);
  const [createTripOpen, setCreateTripOpen] = useState(false);
  const [stopFilter, setStopFilter] = useState("");
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);
  const [fitStopsRequest, setFitStopsRequest] = useState(0);
  /**
   * 「経路」モードで選んだ点（複数 / 要件21・22）。
   *
   * **単一選択（`draft.selected`）とは別に持つ。** こちらは Undo/Redo の
   * 対象にならない一時的な選択（経路探索の経由地を選ぶだけ）であり、下書きの
   * 履歴に混ぜると「選んだだけ」で Undo が 1 手進んでしまう。
   */
  const [routeSelection, setRouteSelection] = useState<Set<number>>(new Set());

  const routePreview = useRoutePreview(datasetId);
  const mapMatch = useMapMatch(datasetId);
  const candidate = useShapeCandidate(datasetId);
  const save = useReplaceShapePoints(datasetId, shapePk);
  const recalcDist = useRecalcShapeDist(datasetId, shapePk);

  const tripMap = useTripMap(datasetId, contextTripPk ?? undefined);
  const datasetBounds = useDatasetBounds(datasetId);
  const stopsBounds = useMemo<Bounds | null>(() => {
    const bounds = datasetBounds.data?.bounds;
    if (!bounds) return null;
    return {
      minLon: bounds.min_lon,
      minLat: bounds.min_lat,
      maxLon: bounds.max_lon,
      maxLat: bounds.max_lat,
    };
  }, [datasetBounds.data]);
  const readonly = summary.data?.dataset.is_readonly ?? false;
  const editable = canEdit && !readonly;
  const stopCandidates = useGeoStops(
    datasetId,
    mapBounds,
    {},
    pickStops && mapBounds !== null,
  );
  const candidateStops = useMemo(
    () => featuresToPoints(stopCandidates.data?.features ?? []),
    [stopCandidates.data],
  );
  const pickedPks = useMemo(() => selectedStopPks(pickedStops), [pickedStops]);
  const pickedSelections = useMemo(
    () =>
      pickedStops.map((point, index) => ({
        point,
        sequence: index + 1,
      })),
    [pickedStops],
  );
  const filteredStops = useMemo(() => {
    const keyword = stopFilter.trim().toLowerCase();
    if (keyword === "") return candidateStops;
    return candidateStops.filter(
      (stop) =>
        stop.stopName.toLowerCase().includes(keyword) ||
        stop.stopId.toLowerCase().includes(keyword),
    );
  }, [candidateStops, stopFilter]);
  const lastPickedPk =
    pickedStops.length > 0 ? pickedStops[pickedStops.length - 1]?.pk : null;

  // --- 取得した点列を下書きへ ------------------------------------------------
  const loadedPoints = pointsQuery.data?.points;
  useEffect(() => {
    if (loadedPoints === undefined) return;
    dispatch({ type: "load", points: loadedPoints });
  }, [loadedPoints]);

  /**
   * 点列を全部読めなかったときは保存させない。
   *
   * 保存は点列の全置換なので、読めなかった末尾を黙って捨ててしまう
   * （要件28 の「往復で失わない」に反する）。
   */
  const incomplete = pointsQuery.data?.truncated ?? false;

  // --- 地図レイヤに渡すコールバック（参照を固定して再生成を避ける）----------
  const handleSelect = useCallback((index: number | null) => {
    dispatch({ type: "select", index });
  }, []);
  const handleMove = useCallback((index: number, lat: number, lon: number) => {
    dispatch({ type: "move", index, lat, lon });
  }, []);
  const handleAppend = useCallback((lat: number, lon: number) => {
    dispatch({ type: "append", lat, lon });
  }, []);
  const handleInsert = useCallback(
    (afterIndex: number, lat: number, lon: number) => {
      dispatch({ type: "insert", index: afterIndex, lat, lon });
    },
    [],
  );
  const handleRemove = useCallback((index: number) => {
    dispatch({ type: "remove", index });
  }, []);
  const handleToggleRouteSelect = useCallback((index: number) => {
    setRouteSelection((previous) => {
      const next = new Set(previous);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  }, []);
  const handlePickStop = useCallback((point: StopPoint) => {
    setPickedStops((previous) => addStop(previous, point));
  }, []);

  // 停留所選択に入ったら、登録済みの停留所全体が見える位置へ寄せる
  useEffect(() => {
    if (pickStops) setFitStopsRequest((previous) => previous + 1);
  }, [pickStops]);

  // **モードを離れたら選択も捨てる。** 経路の選択は「経路」モードでしか
  // 使わないので、他のモードへ切り替えたら次に戻ったとき選び直させる
  // （古い index を持ち越して、直前の編集後にずれた点を指す事故を防ぐ）
  useEffect(() => {
    if (mode !== "route") setRouteSelection(new Set());
  }, [mode]);

  /**
   * 選択中の番号を ref に写す。
   *
   * キーボードの購読を貼り直さずに最新の選択を読むため（貼り直すと
   * ドラッグ中の keydown を取りこぼすことがある）。
   */
  const selectedRef = useRef<number | null>(null);
  selectedRef.current = draft.selected;

  // --- キーボード（取り消し / 削除 / 選択解除）-------------------------------
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target;
      // 入力欄の中ではブラウザの既定動作に任せる（取り消し・文字削除）
      if (
        target instanceof HTMLInputElement ||
        target instanceof HTMLTextAreaElement
      )
        return;

      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        dispatch({ type: event.shiftKey ? "redo" : "undo" });
        // 点の並びが変わりうるので、経路選択の index を持ち越さない
        setRouteSelection(new Set());
        return;
      }
      if (event.key === "Escape") {
        dispatch({ type: "select", index: null });
        return;
      }
      // 選択した頂点を消す。モードを切り替えずに 1 点だけ消せるようにする
      if (event.key === "Delete" || event.key === "Backspace") {
        const index = selectedRef.current;
        if (index !== null) {
          event.preventDefault();
          dispatch({ type: "remove", index });
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  // 選択中の頂点（`noUncheckedIndexedAccess` のため 1 度だけ取り出す）
  const selectedPoint =
    draft.selected === null ? null : (draft.points[draft.selected] ?? null);

  const dirty = isDirty(draft);
  const lengthM = useMemo(() => draftLengthM(draft.points), [draft.points]);

  // 下書きを持ったまま画面を離れると編集が消える。ブラウザに確認させる
  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [dirty]);

  /**
   * 経路探索の結果を下書きへ載せる。**保存はしない。**
   *
   * `range` を渡すと、その区間（両端を含む index）だけを差し替える
   * （「経路」モードで選んだ点の間）。省略すると下書き全体を差し替える
   * （既存の「下書きの点を道路で結ぶ」など）。
   */
  const applyRouteResult = (
    result: RouteResult,
    label: string,
    range?: { from: number; to: number },
  ) => {
    const coordinates = result.geometry?.coordinates ?? [];
    if (coordinates.length < 2) {
      toast.showError(new Error("経路を取得できませんでした。"));
      return;
    }
    if (range) {
      dispatch({
        type: "replaceRange",
        fromIndex: range.from,
        toIndex: range.to,
        points: fromGeoJson(coordinates),
      });
      setRouteSelection(new Set());
    } else {
      dispatch({ type: "replace", points: fromGeoJson(coordinates) });
    }
    const reduced = result.simplification
      ? `（${result.simplification.input_points} → ${result.simplification.output_points} 点に簡略化）`
      : "";
    toast.showSuccess(
      `${label}: ${coordinates.length} 点 / ${(result.distance_m / 1000).toFixed(2)} km${reduced}` +
        "。保存するまで反映されません。",
    );
    for (const warning of result.warnings) {
      if (warning.message) toast.showError(new Error(warning.message));
    }
  };

  // --- 「経路」モード：選んだ点だけを道路経由の経路に置き換える -------------
  const routeSelectionSorted = useMemo(
    () => [...routeSelection].sort((a, b) => a - b),
    [routeSelection],
  );
  const routeSelectionWaypoints = useMemo(
    () =>
      routeSelectionSorted
        .map((index) => draft.points[index])
        .filter((point): point is DraftPoint => point !== undefined)
        .map((point) => ({ lat: point.lat, lon: point.lon })),
    [routeSelectionSorted, draft.points],
  );

  const applyRouteToSelection = () => {
    const first = routeSelectionSorted[0];
    const last = routeSelectionSorted.at(-1);
    if (
      first === undefined ||
      last === undefined ||
      routeSelectionWaypoints.length < 2
    )
      return;
    routePreview.mutate(
      {
        waypoints: routeSelectionWaypoints,
        costing,
        simplify_tolerance_m: tolerance || null,
      },
      {
        onSuccess: (result) =>
          applyRouteResult(result, "選んだ点を道路で結びました", {
            from: first,
            to: last,
          }),
        onError: (error) => toast.showError(error),
      },
    );
  };

  const applyMatchToSelection = () => {
    const first = routeSelectionSorted[0];
    const last = routeSelectionSorted.at(-1);
    if (
      first === undefined ||
      last === undefined ||
      routeSelectionWaypoints.length < 2
    )
      return;
    mapMatch.mutate(
      {
        points: routeSelectionWaypoints,
        costing,
        simplify_tolerance_m: tolerance || null,
      },
      {
        onSuccess: (result) =>
          applyRouteResult(result, "選んだ区間を道路に沿わせました", {
            from: first,
            to: last,
          }),
        onError: (error) => toast.showError(error),
      },
    );
  };

  /**
   * `?seed=1` で開いたときだけ、この便の停留所を直線で結んだ下書きを作る。
   *
   * **「選んだ便の停留所から生成」ボタンを 1 回押したのと同じ処理**を
   * 起動直後に代行するだけである（要件21）。空の形状（`trip_pk` 付きで
   * 新規作成した直後）に限る — 既に点がある形状を誤って上書き提案しない
   * ため、下書きが空のときだけ発火する。1 度だけ走らせ、以後は普通の
   * 手動編集に戻す（`seeded` ガード）。
   *
   * 直線結び（`straight_line`）はエンジン不要で常に成立するため、経路探索
   * エンジンの設定を待たない（軽い下書きを既定にする）。道路に沿わせたい
   * 場合は、開いたあとで「下書きを道路に沿わせる」を適用すればよい。
   */
  const seedRequested = searchParams.get("seed") === "1";
  const seeded = useRef(false);
  useEffect(() => {
    if (seeded.current || !seedRequested) return;
    if (contextTripPk === null || !pointsQuery.isSuccess) return;
    if (draft.points.length > 0) return;
    seeded.current = true;
    candidate.mutate(
      {
        tripPk: contextTripPk,
        mode: "straight_line",
        costing,
        simplify_tolerance_m: tolerance || null,
      },
      {
        onSuccess: (result) =>
          applyRouteResult(result, "この便の停留所を直線で結びました"),
        onError: (error) => toast.showError(error),
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seedRequested, contextTripPk, pointsQuery.isSuccess, draft.points.length]);

  if (pointsQuery.isPending || usage.isPending) {
    return (
      <div className="space-y-4">
        <BlockSkeleton lines={5} label="形状を読み込み中…" />
      </div>
    );
  }
  if (usage.isError || !usage.data) {
    return (
      <div className="space-y-2">
        <p className="text-sm text-[var(--state-error-text)]">
          {ApiError.is(usage.error)
            ? describeError(usage.error).message
            : "形状を読み込めませんでした。"}
        </p>
        <Link
          to={`/datasets/${datasetId}/tables/shapes`}
          className="text-sm text-[var(--ui-accent)] hover:underline"
        >
          形状の一覧へ
        </Link>
      </div>
    );
  }

  const { shape, trips, trip_count: tripCount, shared } = usage.data;
  const routingUsable = canRoute && (capabilities.data?.configured ?? false);
  // **`?trip_pk=` で指定された便が候補に無くても選べるようにする。**
  // `trips` は「この形状を使っている便」だけを持つため、真新しい形状
  // （まだどの便にも使われていない）では `contextTripPk` を渡していても
  // 選択肢に現れず、プルダウンが空欄に見えてしまう。
  const contextTrip = tripMap.data?.trip;
  const pickerTrips =
    contextTripPk !== null &&
    contextTrip !== undefined &&
    contextTrip.pk === contextTripPk &&
    !trips.some((item) => item.pk === contextTripPk)
      ? [
          { pk: contextTrip.pk, trip_id: contextTrip.trip_id, trip_headsign: contextTrip.trip_headsign },
          ...trips,
        ]
      : trips;

  return (
    <div className="space-y-3">
      <header className="flex flex-wrap items-baseline gap-3">
        <div>
          <h1 className="text-lg font-semibold">{shape.shape_id}</h1>
          <p className="text-sm text-[var(--ui-text-muted)]">
            形状 #{shape.pk} / 元 {shape.point_count ?? 0} 点
            {shape.total_distance_m !== null
              ? ` / ${(shape.total_distance_m / 1000).toFixed(2)} km`
              : ""}
            {shape.dist_unit ? ` / 距離単位 ${shape.dist_unit}` : ""}
          </p>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <Link
            to={`/datasets/${datasetId}/tables/shapes?f=shape_id:eq:${encodeURIComponent(
              shape.shape_id,
            )}`}
            className="rounded border border-[var(--ui-border)] px-2 py-1 text-sm hover:bg-[var(--ui-surface-subtle)]"
          >
            表で開く
          </Link>
          <button
            type="button"
            onClick={() => setSaveOpen(true)}
            disabled={
              !editable || !dirty || incomplete || draft.points.length < 2
            }
            className="rounded bg-[var(--ui-accent)] px-3 py-1 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
          >
            保存…
          </button>
        </div>
      </header>

      {/* **共有を最初に見せる**（要件20）。ここを読まずに上書きさせない */}
      {shared && (
        <p className="rounded border border-[var(--state-warning-border)] bg-[var(--state-warning-bg)] px-3 py-2 text-sm text-[var(--state-warning-text)]">
          <Icon name="alertTriangle" size={14} className="mr-1.5 inline align-[-2px]" />
          この形状は <strong>{tripCount} 便</strong>
          で共有されています。既定の保存方法は
          「新しい形状を作り、選んだ便だけ差し替える」です。全便を変えるには保存時に
          「上書き」を選んでください。
        </p>
      )}
      {/* 読み切れなかったら保存を封じる。黙って末尾を捨てないため */}
      {incomplete && (
        <p className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-3 py-2 text-sm text-[var(--state-error-text)]">
          この形状は点が多すぎて全体を読み込めませんでした（上限 20,000
          点）。一部だけを保存すると残りが失われるため、保存を無効にしています。
        </p>
      )}
      {!editable && (
        <p className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-sm bg-[var(--ui-surface)]">
          {readonly
            ? "この Dataset は読み取り専用です。形状は編集できません。"
            : "形状を編集する権限がありません（閲覧のみ）。"}
        </p>
      )}

      <div className="grid gap-4 lg:grid-cols-[17rem_1fr]">
        {/* --- 操作パネル --------------------------------------------------- */}
        <aside className="space-y-4 text-sm">
          <section className="rounded border border-[var(--ui-border)] p-2">
            <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
              地図から便を作る
            </h2>
            <button
              type="button"
              onClick={() => {
                setPickStops((previous) => !previous);
                setMode("select");
              }}
              disabled={!editable}
              aria-pressed={pickStops}
              className={`w-full rounded border px-2 py-1 text-xs disabled:opacity-50 ${
                pickStops
                  ? "border-[var(--ui-accent)] bg-[var(--ui-accent)] text-white"
                  : "border-[var(--ui-border)] hover:bg-[var(--ui-surface-subtle)]"
              }`}
            >
              {pickStops ? "停留所の選択を終了" : "登録済みの停留所を表示して選ぶ"}
            </button>
            {!editable ? (
              <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                便を作るには Dataset の編集権限が必要です。
              </p>
            ) : pickStops ? (
              <>
                <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                  地図の停留所、または下の一覧をクリックした順に停車します。同じ停留所は続けて
                  追加できません。離れた位置でもう一度選ぶと循環・折り返しとして追加されます。
                </p>
                <button
                  type="button"
                  onClick={() => setFitStopsRequest((previous) => previous + 1)}
                  disabled={stopsBounds === null}
                  className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50 hover:bg-[var(--ui-surface-subtle)]"
                >
                  停留所全体を表示
                </button>
                {stopCandidates.isPending && (
                  <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                    停留所を読み込み中…
                  </p>
                )}
                {stopCandidates.isError && (
                  <p className="mt-1 text-xs text-[var(--state-error-text)]">
                    {ApiError.is(stopCandidates.error)
                      ? describeError(stopCandidates.error).message
                      : "停留所を読み込めませんでした。"}
                  </p>
                )}
                {stopCandidates.data?.truncated && (
                  <p className="mt-1 text-xs text-[var(--state-warning-text)]">
                    表示範囲内の停留所が多いため、一部のみ表示しています。地図を拡大してください。
                  </p>
                )}
                {!stopCandidates.isPending && !stopCandidates.isError && (
                  <>
                    <input
                      type="search"
                      value={stopFilter}
                      onChange={(event) => setStopFilter(event.target.value)}
                      placeholder="停留所名・IDで絞り込み"
                      aria-label="停留所を絞り込み"
                      className="mt-2 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs bg-[var(--ui-surface)]"
                    />
                    {candidateStops.length === 0 ? (
                      <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                        この表示範囲に停留所がありません。地図を移動・拡大してください。
                      </p>
                    ) : (
                      <>
                        <ul
                          role="listbox"
                          aria-label="登録済みの停留所"
                          className="mt-1 max-h-48 overflow-y-auto rounded border border-[var(--ui-border)]"
                        >
                          {filteredStops.slice(0, 300).map((stop) => {
                            const selectedCount = pickedStops.filter(
                              (picked) => picked.pk === stop.pk,
                            ).length;
                            const isLast = stop.pk === lastPickedPk;
                            return (
                              <li
                                key={stop.pk}
                                role="option"
                                aria-selected={selectedCount > 0}
                                tabIndex={0}
                                title={
                                  isLast
                                    ? "直前に追加した停留所は続けて追加できません"
                                    : "クリックして停車順に追加"
                                }
                                onClick={() => handlePickStop(stop)}
                                onKeyDown={(event) => {
                                  if (event.key === "Enter" || event.key === " ") {
                                    event.preventDefault();
                                    handlePickStop(stop);
                                  }
                                }}
                                className={`flex cursor-pointer items-center gap-1 border-b border-[var(--ui-border)] px-1.5 py-1 text-xs last:border-b-0 hover:bg-[var(--ui-surface-subtle)] ${
                                  selectedCount > 0
                                    ? "bg-[var(--ui-accent-soft)]"
                                    : ""
                                } ${isLast ? "opacity-60" : ""}`}
                              >
                                <span className="min-w-0 flex-1 truncate">
                                  {stop.stopName || "(名称なし)"}
                                </span>
                                <span className="shrink-0 text-[var(--ui-text-muted)]">
                                  {stop.stopId}
                                </span>
                                {selectedCount > 0 && (
                                  <span className="shrink-0 text-[var(--ui-accent)]">
                                    {selectedCount}回
                                  </span>
                                )}
                              </li>
                            );
                          })}
                        </ul>
                        {filteredStops.length === 0 && (
                          <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                            一致する停留所がありません。
                          </p>
                        )}
                        {filteredStops.length > 300 && (
                          <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                            上位 300 件を表示しています。絞り込んでください。
                          </p>
                        )}
                      </>
                    )}
                  </>
                )}
              </>
            ) : (
              pickedStops.length > 0 && (
                <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                  選択した停留所 {pickedStops.length} か所（「選ぶ」を押すと続きから選べます）
                </p>
              )
            )}

            {pickedStops.length > 0 && (
              <div className="mt-2 space-y-1">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium">
                    停車順（{pickedStops.length}）
                  </span>
                  <button
                    type="button"
                    onClick={() => setPickedStops([])}
                    className="text-xs text-[var(--ui-text-muted)] hover:underline"
                  >
                    クリア
                  </button>
                </div>
                <p className="text-xs text-[var(--ui-text-muted)]">
                  ドラッグで並び替え、×で選択解除できます。
                </p>
                <ol className="max-h-48 space-y-1 overflow-y-auto">
                  {pickedStops.map((stop, index) => (
                    <li
                      key={`${stop.pk}-${index}`}
                      draggable
                      onDragStart={(event) => {
                        setDragIndex(index);
                        event.dataTransfer.effectAllowed = "move";
                        event.dataTransfer.setData("text/plain", String(index));
                      }}
                      onDragOver={(event) => {
                        event.preventDefault();
                        event.dataTransfer.dropEffect = "move";
                        if (dragOverIndex !== index) setDragOverIndex(index);
                      }}
                      onDragLeave={() => {
                        if (dragOverIndex === index) setDragOverIndex(null);
                      }}
                      onDrop={(event) => {
                        event.preventDefault();
                        const transferred = Number(
                          event.dataTransfer.getData("text/plain"),
                        );
                        const from =
                          dragIndex !== null && Number.isInteger(dragIndex)
                            ? dragIndex
                            : Number.isInteger(transferred)
                              ? transferred
                              : null;
                        if (from !== null) {
                          setPickedStops((previous) =>
                            moveStopTo(previous, from, index),
                          );
                        }
                        setDragIndex(null);
                        setDragOverIndex(null);
                      }}
                      onDragEnd={() => {
                        setDragIndex(null);
                        setDragOverIndex(null);
                      }}
                      className={`flex items-center gap-1 rounded border px-1.5 py-1 text-xs ${
                        dragOverIndex === index && dragIndex !== index
                          ? "border-[var(--ui-accent)] ring-1 ring-[var(--ui-accent)]"
                          : "border-[var(--ui-border)]"
                      } ${dragIndex === index ? "opacity-50" : ""}`}
                    >
                      <span
                        title="ドラッグして並び替え"
                        aria-hidden="true"
                        className="shrink-0 cursor-grab select-none px-0.5 text-[var(--ui-text-muted)]"
                      >
                        ⋮⋮
                      </span>
                      <span className="w-5 shrink-0 text-right tabular-nums text-[var(--ui-text-muted)]">
                        {index + 1}.
                      </span>
                      <span className="min-w-0 flex-1 truncate" title={stop.stopName}>
                        {stop.stopName || "(名称なし)"}
                        <span className="ml-1 text-[var(--ui-text-muted)]">
                          {stop.stopId}
                        </span>
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setPickedStops((previous) =>
                            moveStop(previous, index, -1),
                          )
                        }
                        disabled={index === 0}
                        aria-label={`${stop.stopName || stop.stopId} を上へ`}
                        title="上へ"
                        className="rounded border border-[var(--ui-border)] px-1 disabled:opacity-30"
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setPickedStops((previous) =>
                            moveStop(previous, index, 1),
                          )
                        }
                        disabled={index === pickedStops.length - 1}
                        aria-label={`${stop.stopName || stop.stopId} を下へ`}
                        title="下へ"
                        className="rounded border border-[var(--ui-border)] px-1 disabled:opacity-30"
                      >
                        ↓
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setPickedStops((previous) =>
                            removeStopAt(previous, index),
                          )
                        }
                        aria-label={`${stop.stopName || stop.stopId} を選択解除`}
                        title="選択解除"
                        className="rounded border border-[var(--ui-border)] px-1 text-[var(--state-error-text)]"
                      >
                        ×
                      </button>
                    </li>
                  ))}
                </ol>
                <button
                  type="button"
                  onClick={() => setCreateTripOpen(true)}
                  disabled={pickedStops.length < 2}
                  title={
                    pickedStops.length < 2
                      ? "停留所を 2 つ以上選んでください"
                      : "この順で停車する便を保存します"
                  }
                  className="w-full rounded bg-[var(--ui-accent)] px-2 py-1 text-xs font-medium text-white disabled:opacity-50"
                >
                  保存…
                </button>
                <p className="text-xs text-[var(--ui-text-muted)]">
                  保存するまで便は作成されません。
                </p>
              </div>
            )}
          </section>

          <section>
            <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
              編集モード
            </h2>
            <div className="grid grid-cols-2 gap-1">
              {(Object.keys(MODE_LABELS) as EditMode[]).map((value) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => {
                    setPickStops(false);
                    setMode(value);
                  }}
                  disabled={!editable}
                  aria-pressed={mode === value}
                  className={`rounded border px-2 py-1 text-xs disabled:opacity-50 ${
                    mode === value
                      ? "border-[var(--ui-accent)] bg-[var(--ui-accent)] text-white"
                      : "border-[var(--ui-border)] hover:bg-[var(--ui-surface-subtle)]"
                  }`}
                >
                  {MODE_LABELS[value]}
                </button>
              ))}
            </div>
            <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
              {MODE_HINTS[mode]}
            </p>
            {editable && (
              <div className="mt-1">
                <SaveModeNotice mode="draft" />
              </div>
            )}
          </section>

          {/* --- 「経路」モード：選んだ点だけを道路沿いにする（要件21・22）--- */}
          {mode === "route" && (
            <section className="rounded border border-[var(--ui-accent)] p-2">
              <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
                選んだ点で経路を作る
              </h2>
              <p className="tabular-nums text-xs">
                {routeSelection.size} 点を選択中
                {routeSelection.size > 0 && (
                  <button
                    type="button"
                    onClick={() => setRouteSelection(new Set())}
                    className="ml-2 text-[var(--ui-accent)] hover:underline"
                  >
                    選択解除
                  </button>
                )}
              </p>
              {!routingUsable ? (
                <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                  {capabilities.data?.reason ??
                    "経路探索エンジンが構成されていません。"}
                </p>
              ) : (
                <>
                  <button
                    type="button"
                    onClick={applyRouteToSelection}
                    disabled={
                      !editable ||
                      routeSelection.size < 2 ||
                      routePreview.isPending
                    }
                    title="選んだ点（index の小さい方から大きい方まで）を、道路経由の経路に置き換えます"
                    className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50"
                  >
                    {routePreview.isPending
                      ? "探索中…"
                      : "選んだ点を道路で結ぶ"}
                  </button>
                  {capabilities.data?.supports_map_matching && (
                    <button
                      type="button"
                      onClick={applyMatchToSelection}
                      disabled={
                        !editable ||
                        routeSelection.size < 2 ||
                        mapMatch.isPending
                      }
                      title="選んだ区間の既存の点を、最寄りの道路に吸着させます"
                      className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50"
                    >
                      {mapMatch.isPending
                        ? "処理中…"
                        : "選んだ区間を道路に沿わせる"}
                    </button>
                  )}
                  <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                    置き換わるのは選んだ範囲だけです。結果は下書きに入るだけで、保存するまで
                    変わりません。
                  </p>
                </>
              )}
            </section>
          )}

          <section>
            <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
              下書き
            </h2>
            <p className="tabular-nums">
              {draft.points.length} 点 / 約 {(lengthM / 1000).toFixed(2)} km
              {dirty && (
                <span className="ml-1 text-[var(--state-warning-text)]">
                  （変更あり）
                </span>
              )}
            </p>
            <div className="mt-1 flex flex-wrap gap-1">
              <button
                type="button"
                onClick={() => dispatch({ type: "undo" })}
                disabled={draft.past.length === 0}
                className="rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-40"
                title="Ctrl+Z"
              >
                ↶ 取り消し（{draft.past.length}）
              </button>
              <button
                type="button"
                onClick={() => dispatch({ type: "redo" })}
                disabled={draft.future.length === 0}
                className="rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-40"
                title="Ctrl+Shift+Z"
              >
                ↷ やり直し（{draft.future.length}）
              </button>
              <button
                type="button"
                onClick={() => dispatch({ type: "reverse" })}
                disabled={!editable || draft.points.length < 2}
                className="rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-40"
                title="始点と終点を入れ替える（折り返し便の形状を作るとき）"
              >
                ⇄ 逆順
              </button>
              <button
                type="button"
                onClick={() => dispatch({ type: "reset" })}
                disabled={!dirty}
                className="rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-40"
              >
                編集前に戻す
              </button>
            </div>
            {selectedPoint !== null && draft.selected !== null && (
              <SelectedVertex
                index={draft.selected}
                point={selectedPoint}
                editable={editable}
                onMove={(lat, lon) => {
                  if (draft.selected !== null)
                    handleMove(draft.selected, lat, lon);
                }}
                onRemove={() => {
                  if (draft.selected !== null) handleRemove(draft.selected);
                }}
              />
            )}
          </section>

          <section>
            <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
              簡略化
            </h2>
            <label className="flex items-center gap-2 text-xs">
              許容誤差
              <input
                type="number"
                min={0}
                max={100}
                step={1}
                value={tolerance}
                onChange={(event) => setTolerance(Number(event.target.value))}
                className="w-16 rounded border border-[var(--ui-border)] px-1 py-0.5 text-right tabular-nums bg-[var(--ui-surface)]"
              />
              m
            </label>
            <button
              type="button"
              onClick={() => {
                const reduced = simplifyDraft(draft.points, tolerance);
                if (reduced.length === draft.points.length) {
                  toast.showSuccess("減らせる点はありませんでした。");
                  return;
                }
                dispatch({ type: "replace", points: reduced });
                toast.showSuccess(
                  `${draft.points.length} → ${reduced.length} 点に減らしました（取り消せます）。`,
                );
              }}
              disabled={!editable || draft.points.length < 3}
              className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50"
            >
              下書きを簡略化する
            </button>
          </section>

          {/* --- 経路探索（Preview のみ / 要件22）--------------------------- */}
          <section>
            <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
              経路探索
            </h2>

            {/* **エンジン不要で常に使える。** 停留所を直線で結ぶだけの軽い下書きを
                既定にする（要件21）。道路に沿わせたい場合は、この下の
                「下書きを道路に沿わせる」を続けて使う（エンジンが必要）。 */}
            <button
              type="button"
              onClick={() => {
                if (contextTripPk === null) return;
                candidate.mutate(
                  {
                    tripPk: contextTripPk,
                    mode: "straight_line",
                    costing,
                    simplify_tolerance_m: tolerance || null,
                  },
                  {
                    onSuccess: (result) =>
                      applyRouteResult(result, "この便の停留所を直線で結びました"),
                    onError: (error) => toast.showError(error),
                  },
                );
              }}
              disabled={!editable || contextTripPk === null}
              className="w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50"
              title="下の「停留所を重ねる便」で選んだ便の停留所を直線で結びます（道路には沿いません。エンジン不要で常に使えます）"
            >
              {candidate.isPending ? "生成中…" : "選んだ便の停留所を直線で結ぶ"}
            </button>

            {!capabilities.data?.configured ? (
              <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                {capabilities.data?.reason ??
                  "経路探索エンジンが構成されていません。道路に沿わせる操作は使えません（直線で結ぶことはできます）。"}
              </p>
            ) : (
              <>
                <label className="mt-2 block text-xs">
                  costing
                  <select
                    value={costing}
                    onChange={(event) => setCosting(event.target.value)}
                    className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-1 py-1 text-sm bg-[var(--ui-surface)]"
                  >
                    {capabilities.data.costings.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                </label>
                <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                  結果は下書きに入るだけです。保存するまで変わりません。
                </p>
                <button
                  type="button"
                  onClick={() =>
                    routePreview.mutate(
                      {
                        waypoints: draft.points.map((point) => ({
                          lat: point.lat,
                          lon: point.lon,
                        })),
                        costing,
                        simplify_tolerance_m: tolerance || null,
                      },
                      {
                        onSuccess: (result) =>
                          applyRouteResult(result, "経路で結びました"),
                        onError: (error) => toast.showError(error),
                      },
                    )
                  }
                  disabled={
                    !editable ||
                    !routingUsable ||
                    draft.points.length < 2 ||
                    draft.points.length >
                      (capabilities.data.max_waypoints || 50) ||
                    routePreview.isPending
                  }
                  className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50"
                >
                  {routePreview.isPending
                    ? "探索中…"
                    : "下書きの点を道路で結ぶ"}
                </button>
                {draft.points.length >
                  (capabilities.data.max_waypoints || 50) && (
                  <p className="mt-1 text-xs text-[var(--state-warning-text)]">
                    経由地の上限（{capabilities.data.max_waypoints}{" "}
                    点）を超えています。 先に簡略化してください。
                  </p>
                )}
                {capabilities.data.supports_map_matching && (
                  <button
                    type="button"
                    onClick={() =>
                      mapMatch.mutate(
                        {
                          points: draft.points.map((point) => ({
                            lat: point.lat,
                            lon: point.lon,
                          })),
                          costing,
                          simplify_tolerance_m: tolerance || null,
                        },
                        {
                          onSuccess: (result) =>
                            applyRouteResult(result, "道路に吸着しました"),
                          onError: (error) => toast.showError(error),
                        },
                      )
                    }
                    disabled={
                      !editable || !routingUsable || draft.points.length < 2
                    }
                    className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50"
                  >
                    {mapMatch.isPending ? "処理中…" : "下書きを道路に沿わせる"}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    if (contextTripPk === null) return;
                    candidate.mutate(
                      {
                        tripPk: contextTripPk,
                        mode: "route",
                        costing,
                        simplify_tolerance_m: tolerance || null,
                      },
                      {
                        onSuccess: (result) =>
                          applyRouteResult(
                            result,
                            "停留所から道路沿いの経路を生成しました",
                          ),
                        onError: (error) => toast.showError(error),
                      },
                    );
                  }}
                  disabled={
                    !editable || !routingUsable || contextTripPk === null
                  }
                  className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50"
                  title="下に選んだ便の停留所を経由地にして、経路探索エンジンで道路沿いの経路を作ります"
                >
                  {candidate.isPending
                    ? "生成中…"
                    : "選んだ便の停留所から道路沿いに生成"}
                </button>
              </>
            )}
          </section>

          {/* --- 参照する便（停留所を重ねる）------------------------------- */}
          <section>
            <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
              停留所を重ねる便
            </h2>
            <select
              value={contextTripPk ?? ""}
              onChange={(event) =>
                setContextTripPk(
                  event.target.value ? Number(event.target.value) : null,
                )
              }
              className="w-full rounded border border-[var(--ui-border)] px-1 py-1 text-sm bg-[var(--ui-surface)]"
            >
              <option value="">表示しない</option>
              {pickerTrips.map((trip) => (
                <option key={trip.pk} value={trip.pk}>
                  {trip.trip_id}
                  {trip.trip_headsign ? ` / ${trip.trip_headsign}` : ""}
                </option>
              ))}
            </select>
            {usage.data.trips_truncated && (
              <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
                この形状を使う便が多いため、先頭 {trips.length}{" "}
                便のみ表示しています。
              </p>
            )}
            {contextTripPk !== null && (
              <Link
                to={`/datasets/${datasetId}/trips/${contextTripPk}`}
                className="mt-1 inline-block text-xs text-[var(--ui-accent)] hover:underline"
              >
                この便を開く
              </Link>
            )}
          </section>

          {/* --- 距離の再計算（要件23）------------------------------------- */}
          <section>
            <h2 className="mb-1 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)]">
              shape_dist_traveled
            </h2>
            <p className="text-xs text-[var(--ui-text-muted)]">
              保存済みの点列に対して累積距離を計算します（下書きには効きません）。
            </p>
            <button
              type="button"
              onClick={() =>
                recalcDist.mutate(
                  { version: null, dry_run: true },
                  {
                    onSuccess: (result) => setRecalc(result),
                    onError: (error) => toast.showError(error),
                  },
                )
              }
              disabled={recalcDist.isPending}
              className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-xs disabled:opacity-50"
            >
              {recalcDist.isPending ? "計算中…" : "再計算の結果を確認する"}
            </button>
          </section>
        </aside>

        {/* --- 地図 --------------------------------------------------------- */}
        <div className="space-y-2">
          <div className="relative h-[70vh] overflow-hidden rounded border border-[var(--ui-border)]">
            <LeafletMap
              center={JAPAN_CENTER}
              zoom={JAPAN_ZOOM}
              preferCanvas
              className="h-full w-full"
            >
              <MapTileLayer state={tileState} />
              <MapBoundsWatcher
                onChange={(next) => setMapBounds(next)}
              />
              <FitToStopsBounds request={fitStopsRequest} bounds={stopsBounds} />
              <FitToDraft points={draft.original} />
              {tripMap.data && (
                <FitToTripStops
                  tripPk={contextTripPk}
                  points={tripStopsToPoints(tripMap.data.stops)}
                />
              )}
              {tripMap.data && !pickStops && (
                <StopsLayer
                  points={tripStopsToPoints(tripMap.data.stops)}
                  datasetId={datasetId}
                  showSequence
                />
              )}
              {pickStops && (
                <>
                  <StopPickerLayer
                    points={candidateStops}
                    selectedPks={pickedPks}
                    onPick={handlePickStop}
                  />
                  <SelectedStopsLayer selections={pickedSelections} />
                </>
              )}
              <ShapeEditLayer
                points={draft.points}
                reference={dirty ? draft.original : []}
                selected={draft.selected}
                mode={editable ? mode : "select"}
                onSelect={handleSelect}
                onMove={handleMove}
                onAppend={handleAppend}
                onInsert={handleInsert}
                onRemove={handleRemove}
                routeSelection={routeSelection}
                onToggleRouteSelect={handleToggleRouteSelect}
                interactive={!pickStops}
              />
            </LeafletMap>
            {tileState.failed && <TileErrorNotice onRetry={tileState.retry} />}
          </div>

          <p className="text-xs text-[var(--ui-text-muted)]">
            {pickStops
              ? "水色の丸が登録済みの停留所です。クリックした順に番号付きの橙の丸が増え、左の一覧で並べ替え・削除できます。"
              : "赤い線が下書き、点線が編集前の形状です。橙色の丸が始点と終点、青色の丸は「経路」モードで選んだ点です。移動モードでは"}
            {!pickStops && (
              <>
                <strong>頂点をそのままドラッグ</strong>
                できます（何もない場所をドラッグすると地図が動きます）。
              </>
            )}
          </p>

          {recalc !== null && (
            <RecalcPanel
              result={recalc}
              busy={recalcDist.isPending}
              canApply={editable && recalc.dry_run}
              onClose={() => setRecalc(null)}
              onApply={() =>
                recalcDist.mutate(
                  { version: shape.version, dry_run: false },
                  {
                    onSuccess: (applied) => {
                      setRecalc(applied);
                      toast.showSuccess(
                        `${applied.affected_rows} 点の距離を ${applied.unit} 単位で書き換えました。`,
                      );
                    },
                    onError: (error) => toast.showError(error),
                  },
                )
              }
            />
          )}
        </div>
      </div>

      {createTripOpen && (
        <CreateTripFromStopsDialog
          datasetId={datasetId}
          shapePk={shapePk}
          shapeId={shape.shape_id}
          stops={pickedStops}
          onClose={() => setCreateTripOpen(false)}
          onCreated={(tripPk) => {
            setCreateTripOpen(false);
            void navigate(`/datasets/${datasetId}/trips/${tripPk}`);
          }}
        />
      )}

      {saveOpen && (
        <SaveDialog
          shapeId={shape.shape_id}
          version={shape.version}
          tripCount={tripCount}
          shared={shared}
          trips={trips}
          pointCount={draft.points.length}
          defaultTripPk={contextTripPk}
          busy={save.isPending}
          onCancel={() => setSaveOpen(false)}
          onSubmit={(input) =>
            save.mutate(
              { ...input, points: draft.points },
              {
                onSuccess: (result) => {
                  setSaveOpen(false);
                  toast.showSuccess(
                    result.created_shape
                      ? `新しい形状 ${result.shape.shape_id} を作成し、1 便を差し替えました。`
                      : `形状 ${result.shape.shape_id} を上書きしました（${result.affected_trips} 便に影響）。`,
                  );
                  if (result.created_shape) {
                    // 作成した形状の編集画面へ移す（続けて直せるように）
                    void navigate(
                      `/datasets/${datasetId}/shapes/${result.shape.pk}`,
                    );
                  }
                },
                onError: (error) => toast.showError(error),
              },
            )
          }
        />
      )}
    </div>
  );
}

/**
 * 選択した頂点の座標（UI 設計 8章）。
 *
 * **ドラッグだけを唯一の手段にしない。** 理由が 2 つある。
 *
 *   1. キーボードだけで操作する利用者には、ドラッグは経路が無い
 *   2. 「緯度経度を指定値に合わせたい」場面がある。地図をつまんで
 *      小数第 6 位を合わせるのは無理である
 *
 * `shape_points` の表は編集できない（1 点だけ直すと `shapes.geom` が
 * 追従しないため塞いだ）ので、**数値で直す経路はここしかない**。
 *
 * 入力中は下書きへ流さず、確定（Enter / フォーカスを外す）で 1 手にする。
 * 1 文字ごとに反映すると履歴が埋まり Undo が使えない。
 */
function SelectedVertex({
  index,
  point,
  editable,
  onMove,
  onRemove,
}: {
  index: number;
  point: DraftPoint;
  editable: boolean;
  onMove: (lat: number, lon: number) => void;
  onRemove: () => void;
}) {
  const [lat, setLat] = useState(point.lat.toFixed(6));
  const [lon, setLon] = useState(point.lon.toFixed(6));

  // ドラッグで動いたら入力欄も追従させる（表示が食い違わないように）
  useEffect(() => {
    setLat(point.lat.toFixed(6));
    setLon(point.lon.toFixed(6));
  }, [point.lat, point.lon]);

  const latValue = Number(lat);
  const lonValue = Number(lon);
  const latError =
    !Number.isFinite(latValue) || latValue < -90 || latValue > 90;
  const lonError =
    !Number.isFinite(lonValue) || lonValue < -180 || lonValue > 180;

  const commit = () => {
    if (latError || lonError) return;
    if (latValue === point.lat && lonValue === point.lon) return;
    onMove(latValue, lonValue);
  };

  return (
    <div className="mt-2 rounded border border-[var(--ui-border)] p-2">
      <div className="flex items-baseline gap-2">
        <span className="text-xs font-medium">選択中: #{index + 1}</span>
        <button
          type="button"
          onClick={onRemove}
          disabled={!editable}
          title="Delete キーでも消せます"
          className="ml-auto rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-xs text-[var(--state-error-text)] disabled:opacity-40"
        >
          この点を削除
        </button>
      </div>

      <div className="mt-1 grid grid-cols-2 gap-2">
        <label className="text-xs">
          緯度
          <input
            type="text"
            inputMode="decimal"
            value={lat}
            disabled={!editable}
            aria-invalid={latError}
            onChange={(event) => setLat(event.target.value)}
            onBlur={commit}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                commit();
              }
            }}
            className={`mt-0.5 w-full rounded border px-1 py-0.5 text-xs tabular-nums ${
              latError
                ? "border-[var(--state-error-border)]"
                : "border-[var(--ui-border)]"
            } bg-[var(--ui-surface)]`}
          />
        </label>
        <label className="text-xs">
          経度
          <input
            type="text"
            inputMode="decimal"
            value={lon}
            disabled={!editable}
            aria-invalid={lonError}
            onChange={(event) => setLon(event.target.value)}
            onBlur={commit}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                commit();
              }
            }}
            className={`mt-0.5 w-full rounded border px-1 py-0.5 text-xs tabular-nums ${
              lonError
                ? "border-[var(--state-error-border)]"
                : "border-[var(--ui-border)]"
            } bg-[var(--ui-surface)]`}
          />
        </label>
      </div>
      {(latError || lonError) && (
        <p className="mt-1 text-xs text-[var(--state-error-text)]">
          緯度は -90〜90、経度は -180〜180 の数値で入力してください。
        </p>
      )}
      <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
        Enter または入力欄を離れると下書きに反映します（Ctrl+Z で戻せます）。
      </p>
    </div>
  );
}

/**
 * 再計算の結果（要件23）。
 *
 * **算出方法と影響行数を必ず出す。** 距離の意味が変わる操作なので、
 * 何をどう計算したかを見せないまま適用させない。
 */
function RecalcPanel({
  result,
  busy,
  canApply,
  onApply,
  onClose,
}: {
  result: RecalcResult;
  busy: boolean;
  canApply: boolean;
  onApply: () => void;
  onClose: () => void;
}) {
  return (
    <section className="rounded border border-[var(--ui-border)] p-3 text-sm">
      <div className="flex items-baseline gap-2">
        <h2 className="font-medium">距離の再計算</h2>
        {canApply && (
          <button
            type="button"
            onClick={onApply}
            disabled={busy}
            className="ml-auto rounded bg-[var(--ui-accent)] px-2 py-1 text-xs font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
          >
            {busy ? "適用中…" : "この内容で書き換える"}
          </button>
        )}
        <button
          type="button"
          onClick={onClose}
          className={`text-xs text-[var(--ui-text-muted)] hover:underline ${canApply ? "" : "ml-auto"}`}
        >
          閉じる
        </button>
      </div>
      <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
        算出方法:{" "}
        {result.algorithm === "cumulative_geodesic"
          ? "測地距離の累積"
          : result.algorithm}
        （{result.algorithm}） / 単位: {result.unit} / 対象{" "}
        {result.affected_rows} 点
        {result.applied
          ? " / 適用済み"
          : result.dry_run
            ? " / 試算のみ（未適用）"
            : ""}
      </p>
      <div className="mt-2 max-h-52 overflow-auto">
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-[var(--ui-surface-subtle)] text-left bg-[var(--ui-surface)]">
            <tr>
              <th className="px-2 py-1">順序</th>
              <th className="px-2 py-1 text-right">現在</th>
              <th className="px-2 py-1 text-right">再計算後</th>
            </tr>
          </thead>
          <tbody>
            {result.preview.map((row) => (
              <tr
                key={row.shape_pt_sequence}
                className="border-t border-[var(--ui-border)]"
              >
                <td className="px-2 py-0.5 tabular-nums">
                  {row.shape_pt_sequence}
                </td>
                <td className="px-2 py-0.5 text-right tabular-nums">
                  {row.before ?? "—"}
                </td>
                <td className="px-2 py-0.5 text-right tabular-nums">
                  {row.after}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {result.preview_truncated && (
        <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
          先頭 {result.preview.length} 点のみ表示。
        </p>
      )}
    </section>
  );
}

interface SaveInput {
  version: number;
  mode: "new_shape" | "overwrite";
  new_shape_id: string | null;
  apply_to_trip_pk: number | null;
  recalc_dist: boolean;
}

/**
 * 保存ダイアログ（要件20 / API 設計 6-6）。
 *
 * **既定は「新しい形状を作る」。** 上書きは影響する便の数を見せたうえで
 * 明示的に選ばせる。1 便を直したつもりで他の便の経路まで変わるのが
 * この画面で最も避けたい事故である。
 */
function SaveDialog({
  shapeId,
  version,
  tripCount,
  shared,
  trips,
  pointCount,
  defaultTripPk,
  busy,
  onCancel,
  onSubmit,
}: {
  shapeId: string;
  version: number;
  tripCount: number;
  shared: boolean;
  trips: { pk: number; trip_id: string; trip_headsign: string | null }[];
  pointCount: number;
  defaultTripPk: number | null;
  busy: boolean;
  onCancel: () => void;
  onSubmit: (input: SaveInput) => void;
}) {
  // **便が 0 の形状には「新しい形状を作る」を選ばせない。** どの便にも紐付いて
  // いない形状は差し替え先の便が無く、選ばせても行き止まりにしかならない
  // （このダイアログを開く前に確かめず、開いてから気付かせない）
  const hasTrips = trips.length > 0;
  const [mode, setMode] = useState<"new_shape" | "overwrite">(
    hasTrips ? "new_shape" : "overwrite",
  );
  const [tripPk, setTripPk] = useState<number | null>(
    defaultTripPk ?? trips[0]?.pk ?? null,
  );
  const [newShapeId, setNewShapeId] = useState("");
  const [recalcDist, setRecalcDist] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);

  const missingTrip = mode === "new_shape" && tripPk === null;
  const needsAcknowledgement = mode === "overwrite" && shared && !acknowledged;

  return (
    <ConfirmDialog
      open
      title={`形状 ${shapeId} を保存`}
      confirmLabel={
        mode === "overwrite"
          ? `${tripCount} 便に反映して上書き`
          : "新しい形状として保存"
      }
      destructive={mode === "overwrite" && shared}
      busy={busy}
      disabledReason={
        missingTrip
          ? "差し替える便を選んでください（新しい形状はどの便かに結び付ける必要があります）。"
          : needsAcknowledgement
            ? "共有されている形状を上書きします。影響を確認してチェックしてください。"
            : null
      }
      onCancel={onCancel}
      onConfirm={() =>
        onSubmit({
          version,
          mode,
          new_shape_id: mode === "new_shape" && newShapeId ? newShapeId : null,
          apply_to_trip_pk: mode === "new_shape" ? tripPk : null,
          recalc_dist: recalcDist,
        })
      }
    >
      <p>
        下書きの <strong>{pointCount} 点</strong>
        で点列を置き換えます。この形状は現在 {tripCount} 便が使用しています。
      </p>

      <fieldset className="mt-3 space-y-2">
        <legend className="text-xs font-semibold text-[var(--ui-text-muted)]">
          保存方法
        </legend>

        <label className="flex gap-2">
          <input
            type="radio"
            name="save-mode"
            checked={mode === "new_shape"}
            disabled={!hasTrips}
            onChange={() => setMode("new_shape")}
            className="mt-1"
          />
          <span>
            <span
              className={`font-medium ${!hasTrips ? "text-[var(--ui-disabled-text)] dark:text-[var(--ui-disabled-text)]" : ""}`}
            >
              新しい形状を作る{hasTrips ? "（推奨）" : ""}
            </span>
            <span className="block text-xs text-[var(--ui-text-muted)]">
              {hasTrips
                ? "選んだ便だけを新しい形状に向けます。他の便は変わりません。"
                : "この形状はどの便にも使われていないため選べません（差し替え先の便がありません）。"}
            </span>
          </span>
        </label>

        {mode === "new_shape" && (
          <div className="ml-6 space-y-2">
            <label className="block text-xs">
              差し替える便
              <select
                value={tripPk ?? ""}
                onChange={(event) =>
                  setTripPk(
                    event.target.value ? Number(event.target.value) : null,
                  )
                }
                className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-1 py-1 text-sm bg-[var(--ui-surface)]"
              >
                <option value="">選択してください</option>
                {trips.map((trip) => (
                  <option key={trip.pk} value={trip.pk}>
                    {trip.trip_id}
                    {trip.trip_headsign ? ` / ${trip.trip_headsign}` : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-xs">
              新しい shape_id（省略すると自動採番）
              <input
                type="text"
                value={newShapeId}
                onChange={(event) => setNewShapeId(event.target.value)}
                placeholder={`${shapeId}_2`}
                className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-1 py-1 text-sm bg-[var(--ui-surface)]"
              />
            </label>
          </div>
        )}

        <label className="flex gap-2">
          <input
            type="radio"
            name="save-mode"
            checked={mode === "overwrite"}
            onChange={() => setMode("overwrite")}
            className="mt-1"
          />
          <span>
            <span className="font-medium">この形状を上書きする</span>
            <span className="block text-xs text-[var(--ui-text-muted)]">
              {hasTrips ? (
                <>
                  この形状を使う <strong>{tripCount} 便すべて</strong>
                  の経路が変わります。
                </>
              ) : (
                "この形状はどの便にも使われていないため、上書きしても他の便に影響しません。"
              )}
            </span>
          </span>
        </label>

        {mode === "overwrite" && shared && (
          <label className="ml-6 flex gap-2 rounded border border-[var(--state-warning-border)] bg-[var(--state-warning-bg)] px-2 py-1 text-xs text-[var(--state-warning-text)]">
            <input
              type="checkbox"
              checked={acknowledged}
              onChange={(event) => setAcknowledged(event.target.checked)}
              className="mt-0.5"
            />
            {tripCount} 便に影響することを理解しました。
          </label>
        )}
      </fieldset>

      <label className="mt-3 flex items-center gap-2 text-xs">
        <input
          type="checkbox"
          checked={recalcDist}
          onChange={(event) => setRecalcDist(event.target.checked)}
        />
        shape_dist_traveled を同時に再計算する（測地距離の累積）
      </label>
    </ConfirmDialog>
  );
}
