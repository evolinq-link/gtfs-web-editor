import { Suspense, lazy, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { FilterableSelect } from "../../components/FilterableSelect";
import { QueryError } from "../../components/QueryError";
import { BlockSkeleton, SkeletonRows } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { disabledReason } from "../../lib/permissionReason";
import { useDatasetSummary } from "../datasets/useDatasets";
import { useAllTableRows } from "../tables/useTableData";
import { FareExcelImportExport } from "./FareExcelImportExport";
import { RouteFareList } from "./RouteFareList";
import { zoneColor } from "./zoneColor";
import type { RouteStop } from "./ZoneMapEditor";

/**
 * 地図は Leaflet を読むので**遅延読み込み**にする（表だけ使う人に 190KB を
 * 読ませない）。`ShapeEditor` と同じ扱い。
 */
const ZoneMapEditor = lazy(() =>
  import("./ZoneMapEditor").then((module) => ({ default: module.ZoneMapEditor })),
);

/**
 * ゾーン制運賃（UI 設計 13章）。
 *
 * 作業は 2 段ある。**順番に並べて、片方だけで終われないようにする。**
 *
 *   1. 停留所にゾーンを付ける（`stops.zone_id`）
 *   2. ゾーン × ゾーンの運賃表を埋める（`fare_rules` の origin/destination）
 *
 * **ゾーンの付いていない停留所を数えて出す。** 運賃表を埋めても、ゾーンが無い
 * 停留所は運賃が引けない。表だけ作って終わった気になるのを防ぐ。
 */
interface ZoneSetup {
  /** 絞り込んだ路線（絞っていなければ `null`）。 */
  route_pk: number | null;
  zones: { zone_id: string; label: string; stop_count: number }[];
  zone_count: number;
  stops_without_zone: number;
  zone_rule_count: number;
  /**
   * ゾーン × ゾーンの表として編集できる規模か。
   *
   * **対キロ制のデータはゾーンが停留所と同じ数だけある**（実フィードで 1,034
   * ゾーン / 54,786 規則）。表にすると 100 万個の入力欄になり画面が固まるので、
   * サーバが規模を見て false を返す。
   */
  matrix_editable: boolean;
  matrix_zone_limit: number;
  entries: {
    origin_id: string;
    destination_id: string;
    origin_label: string;
    destination_label: string;
    price: string;
    fare_id: string;
  }[];
}

interface ZoneAssignResult {
  zone_id: string | null;
  updated: number;
  /**
   * 別のゾーンから上書きされる停留所（要件16）。
   *
   * **他の路線がこの停留所を使っていても、ここでは分からない。** GTFS は
   * ゾーンを停留所に 1 つしか持てないため、路線ごとに別画面で編集していると
   * 気付かず塗り替えることがある。件数だけでなく変更前後の値を見せて、
   * 利用者に判断させる。
   */
  replaced: { stop_id: string; stop_name: string | null; zone_id: string; new_zone_id: string | null }[];
}

interface ZoneAssignPlan {
  zoneId: string | null;
  stopPks: number[];
  updated: number;
  replaced: ZoneAssignResult["replaced"];
}

interface MatrixPlan {
  pairs: number;
  route_pk: number | null;
  fares: { fare_id: string; price: string }[];
  replaced_zone_rules: number;
  removed_other_rules: number;
  removed_route_zone_rules: number;
  removed_fares: string[];
  stops_without_zone: number;
}

/** 一覧の値を表示用の文字にする（参照展開が来ても `[object Object]` にしない）。 */
function cellText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

export function FareZonesPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);

  const toast = useToast();
  const queryClient = useQueryClient();
  const datasetSummary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canEdit = datasetSummary.data?.dataset.permissions.edit_gtfs ?? false;
  const reason = disabledReason("edit_gtfs", canEdit, {
    readonly: datasetSummary.data?.dataset.is_readonly ?? false,
  });

  const [mode, setMode] = useState<"map" | "table">("map");
  // --- 1. ゾーンの割り当て（路線ごと）-----------------------------------------
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [zoneInput, setZoneInput] = useState("");
  const [routePk, setRoutePk] = useState<number | "">("");

  /**
   * ゾーンの一覧とゾーン間の運賃表。
   *
   * **路線を選んでいれば、その路線に絞る。** 複数路線がそれぞれ独自のゾーンを
   * 作ると、Dataset 全体では上限（40）を超えて section 2 の表が出せなくなる
   * ことがある（1 路線あたりは 20〜30 でも合計で超える）。路線で絞れば、
   * その路線ぶんだけで上限を判定できるので、他の路線の事情で編集が止まらない。
   * 路線を選んでいないときは Dataset 全体のまま（少数ゾーンで運用する事業者向け）。
   */
  const setup = useQuery({
    queryKey: ["dataset", datasetId, "fares", "zones", routePk],
    queryFn: () =>
      api.get<ZoneSetup>(`/api/datasets/${datasetId}/fares/zones`, {
        query: { route_pk: routePk === "" ? undefined : routePk },
      }),
  });
  /**
   * 名称のうしろに ID を添えるか。
   *
   * **主に出すのは名称。** ゾーンを決める作業では「西町」「市役所前」で選ぶ。
   * `1_01` のようなコードは、同名の停留所を見分けるときや原本と突き合わせる
   * ときだけ要るので、頼まれたら出す。
   */
  const [showIds, setShowIds] = useState(false);

  const routes = useAllTableRows(datasetId, "routes", "routes");
  const routeOptions = useMemo(
    () =>
      (routes.data ?? []).map((row) => ({
        pk: row.pk,
        label:
          cellText(row["route_long_name"]) ||
          cellText(row["route_short_name"]) ||
          cellText(row["route_id"]) ||
          `#${row.pk}`,
      })),
    [routes.data],
  );

  /**
   * その路線の停留所（**停車順**）。
   *
   * **並びが停車順でないと選べない。** ゾーンは路線に沿って連続するので、
   * 「ここから〜ここまで」で挟む操作が要る。名前順・pk 順では挟んだ範囲が
   * 路線の途中で飛ぶ。順番はサーバが全便の最小 stop_sequence で決める。
   */
  const routeStops = useQuery({
    queryKey: ["dataset", datasetId, "fares", "routeStops", routePk],
    queryFn: () =>
      api.get<{ route: { pk: number; name: string }; stops: RouteStop[] }>(
        `/api/datasets/${datasetId}/fares/zones/route-stops`,
        { query: { route_pk: routePk } },
      ),
    enabled: routePk !== "",
  });

  /**
   * 選んだ範囲から作るゾーン名（「西町～石金」）。
   *
   * **停車順の端どうしで名づける。** 紙の運賃表の見出しがその形であり、
   * 押した順や pk 順で端を決めると、名前と実際の範囲がずれる。
   * 1 停留所だけならその名前をそのまま使う。
   */
  const suggestedZoneName = useMemo(() => {
    const chosen = (routeStops.data?.stops ?? []).filter((stop) => selected.has(stop.pk));
    if (chosen.length === 0) return "";
    const first = chosen[0];
    const last = chosen[chosen.length - 1];
    if (!first || !last) return "";
    const head = first.stop_name || first.stop_id;
    const tail = last.stop_name || last.stop_id;
    return head === tail ? head : `${head}～${tail}`;
  }, [routeStops.data, selected]);

  /**
   * 提案をゾーン名の欄へ置く。
   *
   * **手で入れた名前は上書きしない**（`useRowEditing.applySuggestion` と同じ作法）。
   * 空欄か、前回の提案のままの欄だけを差し替える。選び直すたびに打ち直させない。
   */
  const [appliedSuggestion, setAppliedSuggestion] = useState("");
  useEffect(() => {
    setZoneInput((previous) => {
      if (previous !== "" && previous !== appliedSuggestion) return previous;
      setAppliedSuggestion(suggestedZoneName);
      return suggestedZoneName;
    });
  }, [suggestedZoneName, appliedSuggestion]);

  const [assignPlan, setAssignPlan] = useState<ZoneAssignPlan | null>(null);
  // 選択が変わったら古い試算を持ち越さない（別の停留所ぶんの確認を承認させない）
  useEffect(() => {
    setAssignPlan(null);
  }, [selected]);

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
      setSelected(new Set());
      setAssignPlan(null);
      toast.showSuccess(
        result.zone_id
          ? `${result.updated} 停留所を ${result.zone_id} にしました`
          : `${result.updated} 停留所のゾーンを外しました`,
      );
    },
    onError: (error) => toast.showError(error),
  });

  /**
   * ゾーン割り当てを申請する。**上書きが無ければそのまま確定する。**
   * 上書きが1件でもあれば、変更前後を見せてから利用者に確定させる（要件16）。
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
          setAssignPlan({ zoneId, stopPks, updated: result.updated, replaced: result.replaced });
        },
      },
    );
  };

  // --- 2. 運賃表 -------------------------------------------------------------
  /**
   * ゾーンの一覧（キーは `zone_id`、表示は `label`）。
   *
   * **運賃表の見出し・添字には `label` を出す。** `zone_id` が停留所コードの
   * ままだと、見出しが「101_04・102_04・…」になり判断できない。
   */
  const zones = useMemo(
    () => (setup.data?.zones ?? []).map((zone) => ({ zoneId: zone.zone_id, label: zone.label })),
    [setup.data],
  );
  const [prices, setPrices] = useState<Record<string, string>>({});
  const [symmetric, setSymmetric] = useState(true);
  const [plan, setPlan] = useState<MatrixPlan | null>(null);

  // 既にある運賃表を初期値にする（打ち直させない）
  useEffect(() => {
    const entries = setup.data?.entries;
    if (!entries) return;
    const next: Record<string, string> = {};
    for (const entry of entries)
      next[`${entry.origin_id}\u0000${entry.destination_id}`] = entry.price;
    setPrices(next);
  }, [setup.data?.entries]);

  const keyOf = (origin: string, destination: string) => `${origin}\u0000${destination}`;
  const priceOf = (origin: string, destination: string) => prices[keyOf(origin, destination)] ?? "";

  const setPrice = (origin: string, destination: string, value: string) => {
    setPlan(null);
    setPrices((previous) => {
      const next = { ...previous, [keyOf(origin, destination)]: value };
      // **対称は入力の手間を省くだけ。** 送るのは常に明示した組（片方向だけ
      // 違う運賃の路線が実在するので、サーバ側で勝手に鏡にしない）
      if (symmetric && origin !== destination) next[keyOf(destination, origin)] = value;
      return next;
    });
  };

  const entries = useMemo(
    () =>
      Object.entries(prices)
        .filter(([, value]) => /^\d+(\.\d+)?$/.test(value.trim()))
        .map(([key, value]) => {
          const [origin_id, destination_id] = key.split("\u0000");
          return {
            origin_id: origin_id ?? "",
            destination_id: destination_id ?? "",
            price: value.trim(),
          };
        })
        .filter((entry) => entry.origin_id && entry.destination_id),
    [prices],
  );

  /**
   * 一括で埋める値。
   *
   * **紙の運賃表は同じ金額が大半を占める。** 実物（新幹線市街地線）も 231 マスの
   * うちほとんどが 200 円で、300 円は端の数マスだけだった。全部を一律に埋めて
   * から違うマスだけ直すほうが、1 マスずつ打つより早い。
   */
  const [fillValue, setFillValue] = useState("");
  const fillValid = /^\d+(\.\d+)?$/.test(fillValue.trim());

  const fillAll = () => {
    if (!fillValid) return;
    if (
      Object.values(prices).some((value) => value.trim()) &&
      !window.confirm("いま入れている値を上書きします。よろしいですか？")
    ) {
      return;
    }
    setPlan(null);
    const next: Record<string, string> = {};
    for (const origin of zones) {
      for (const destination of zones) next[keyOf(origin.zoneId, destination.zoneId)] = fillValue;
    }
    setPrices(next);
  };

  /** その行（と、対称なら同じ列）を一律に埋める。 */
  const fillRow = (originZoneId: string) => {
    if (!fillValid) return;
    setPlan(null);
    setPrices((previous) => {
      const next = { ...previous };
      for (const destination of zones) {
        next[keyOf(originZoneId, destination.zoneId)] = fillValue;
        if (symmetric) next[keyOf(destination.zoneId, originZoneId)] = fillValue;
      }
      return next;
    });
  };

  /**
   * ゾーンを全部外してやり直す。
   *
   * **取り込んだデータは停留所ごとにゾーンが振られていることが多い**（対キロ制の
   * フィードは `stops.zone_id` に停留所コードを入れる）。数件のゾーンへまとめ直す
   * には白紙に戻せる必要がある。消える件数を伝えてから実行する。
   */
  const clearZones = useMutation({
    mutationFn: (removeRules: boolean) =>
      api.post<{ stops: number; removed_rules: number }>(
        `/api/datasets/${datasetId}/fares/zones/clear`,
        { remove_rules: removeRules },
      ),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      setSelected(new Set());
      setPrices({});
      setPlan(null);
      toast.showSuccess(
        "ゾーンを全部外しました",
        `停留所 ${result.stops.toLocaleString()} 件 / 消した規則 ${result.removed_rules.toLocaleString()} 件`,
      );
    },
    onError: (error) => toast.showError(error),
  });

  const preview = useMutation({
    mutationFn: () =>
      api.put<MatrixPlan>(`/api/datasets/${datasetId}/fares/zones/matrix`, {
        entries,
        // **路線を選んでいれば、その路線の規則として送る。** ここが今回の要点 —
        // GET 側だけでなく PUT 側も絞らないと、確認と実際の適用がずれる
        route_pk: routePk === "" ? undefined : routePk,
        dry_run: true,
      }),
    onSuccess: (result) => setPlan(result),
    onError: (error) => toast.showError(error),
  });

  const apply = useMutation({
    mutationFn: () =>
      api.put<{ pairs: number; removed_rules: number }>(
        `/api/datasets/${datasetId}/fares/zones/matrix`,
        { entries, route_pk: routePk === "" ? undefined : routePk },
      ),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      setPlan(null);
      toast.showSuccess(
        "ゾーン運賃表を設定しました",
        `${result.pairs} 組 / 消した規則 ${result.removed_rules} 件`,
      );
    },
    onError: (error) => toast.showError(error),
  });

  if (setup.isError) {
    return (
      <QueryError
        message="ゾーンの設定を取得できませんでした。"
        error={setup.error}
        onRetry={() => void setup.refetch()}
      />
    );
  }

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-lg font-semibold">ゾーン制運賃</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          停留所にゾーンを付け、ゾーン間の運賃を決めます（例: エリア A → エリア B は 300 円）。
          <Link
            to={`/datasets/${datasetId}/fares`}
            className="ml-2 text-sky-700 hover:underline dark:text-sky-400"
          >
            運賃の入口へ戻る
          </Link>
        </p>
      </header>

      {/* --- 1. ゾーンの割り当て（路線ごと）-------------------------------- */}
      <section className="rounded border border-slate-200 p-3 dark:border-slate-800">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold">1. 停留所にゾーンを付ける</h2>
          <label className="ml-auto flex items-center gap-1 text-xs">
            <input
              type="checkbox"
              checked={showIds}
              onChange={(event) => setShowIds(event.target.checked)}
            />
            名称（ID）も表示
          </label>
          {/* **地図と一覧で同じ路線・同じ並び・同じ選択を使う。** 切り替えても
              選択が消えないので、地図で選んで一覧で確かめる作業ができる */}
          <div className="inline-flex overflow-hidden rounded border border-slate-300 text-xs dark:border-slate-700">
            {(["map", "table"] as const).map((value) => (
              <button
                key={value}
                type="button"
                onClick={() => setMode(value)}
                className={`px-2 py-0.5 ${
                  mode === value ? "bg-slate-200 font-medium dark:bg-slate-700" : ""
                }`}
              >
                {value === "map" ? "地図で選ぶ" : "一覧で選ぶ"}
              </button>
            ))}
          </div>
        </div>

        {/* **路線を先に選ぶ。** ゾーンは路線に沿って連続するので、全停留所を
            名前順に並べても決められない（停車順で挟めることが要点） */}
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
          <label className="flex items-center gap-1">
            路線
            <FilterableSelect
              className="w-48"
              ariaLabel="路線"
              allLabel="路線を選ぶ"
              value={routePk}
              onChange={(next) => {
                setRoutePk(next === "" ? "" : Number(next));
                setSelected(new Set());
                // section 2 も路線ごとに絞るので、前の路線の確認結果を残さない
                setPlan(null);
                setAssignPlan(null);
              }}
              options={routeOptions.map((route) => ({ value: route.pk, label: route.label }))}
            />
          </label>
          {routePk !== "" && (
            <span className="text-slate-500 dark:text-slate-400">
              {routeStops.data?.stops.length ?? 0} 停留所を**停車順**に並べています。
            </span>
          )}
        </div>

        {routePk === "" ? (
          <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
            路線を選ぶと、その路線の停留所が停車順に出ます。
          </p>
        ) : (
          <>
            {/* --- Excel で出し入れする（一番速い道）------------------------ */}
            <div className="mt-2 rounded border border-slate-200 p-2 dark:border-slate-800">
              <FareExcelImportExport
                datasetId={datasetId}
                routePk={routePk}
                editable={reason === null}
                onApplied={() => {
                  void setup.refetch();
                  void routeStops.refetch();
                }}
              />
            </div>

            {/* --- いまの運賃を確認する（内部値ではなく停留所名で）----------- */}
            <div className="mt-2">
              <RouteFareList datasetId={datasetId} routePk={routePk} />
            </div>

            {/* --- 選択への操作（地図・一覧で共通）------------------------- */}
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
              <span className="text-slate-600 dark:text-slate-300">
                {selected.size > 0 ? `${selected.size} 停留所を選択中` : "停留所を選びます"}
              </span>
              <input
                value={zoneInput}
                onChange={(event) => setZoneInput(event.target.value)}
                placeholder="ゾーン名（例: 西町～石金）"
                list="fare-zone-options"
                title="選んだ範囲から名前を入れます。書き換えればそのまま使います"
                className="w-56 rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
              />
              {suggestedZoneName !== "" && zoneInput !== suggestedZoneName && (
                <button
                  type="button"
                  onClick={() => {
                    setZoneInput(suggestedZoneName);
                    setAppliedSuggestion(suggestedZoneName);
                  }}
                  title="選んだ範囲の名前に戻します"
                  className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700"
                >
                  {suggestedZoneName} にする
                </button>
              )}
              <datalist id="fare-zone-options">
                {/* 候補は表示名を出す。素の zone_id（停留所コード）を打たせない */}
                {zones.map((zone) => (
                  <option key={zone.zoneId} value={zone.label} />
                ))}
              </datalist>
              <button
                type="button"
                disabled={
                  selected.size === 0 ||
                  !zoneInput.trim() ||
                  reason !== null ||
                  previewAssign.isPending ||
                  assign.isPending
                }
                onClick={() => requestAssign(zoneInput.trim())}
                title={reason ?? "選んだ停留所にゾーンを設定します"}
                className="rounded bg-sky-600 px-2 py-1 text-white disabled:opacity-50"
              >
                {previewAssign.isPending ? "確認中…" : "このゾーンにする"}
              </button>
              <button
                type="button"
                disabled={
                  selected.size === 0 ||
                  reason !== null ||
                  previewAssign.isPending ||
                  assign.isPending
                }
                onClick={() => requestAssign(null)}
                title={reason ?? "選んだ停留所のゾーンを外します"}
                className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700"
              >
                ゾーンを外す
              </button>
            </div>

            {/* **上書き前に見せる（要件16）。** 別の路線の画面で既に別の
                ゾーンが入っている停留所を、気付かず塗り替えないようにする */}
            {assignPlan && (
              <div className="mt-2 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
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

            {/* **ゾーンが無い停留所を数えて出す。** 表を埋めても運賃が引けない */}
            {setup.data && setup.data.stops_without_zone > 0 && (
              <p className="mt-2 rounded border border-amber-300 bg-amber-50 px-2 py-1 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
                {/* **路線で絞っているときはその路線の件数。** 絞っていなければ
                    Dataset 全体（切り替えの起点は setup.data.route_pk が持つ） */}
                {setup.data.route_pk !== null ? "この路線で" : "Dataset 全体で"}
                、ゾーンが付いていないのりばが {setup.data.stops_without_zone.toLocaleString()}{" "}
                件あります。 この停留所では運賃が引けません。
              </p>
            )}

            {mode === "map" && (
              <div className="mt-2">
                <Suspense
                  fallback={
                    <div className="p-2">
                      <BlockSkeleton lines={3} label="地図を読み込み中…" />
                    </div>
                  }
                >
                  <ZoneMapEditor
                    datasetId={datasetId}
                    routePk={routePk}
                    stops={routeStops.data?.stops ?? []}
                    selected={selected}
                    onSelectedChange={setSelected}
                    editable={reason === null}
                    showIds={showIds}
                    onChanged={() => {
                      void setup.refetch();
                      void routeStops.refetch();
                    }}
                  />
                </Suspense>
              </div>
            )}

            {mode === "table" && (
              <div className="mt-2 overflow-x-auto rounded border border-slate-200 dark:border-slate-800">
                <table className="w-full text-xs">
                  <thead className="bg-slate-50 text-left dark:bg-slate-900">
                    <tr>
                      <th className="w-8 px-2 py-1">
                        <input
                          type="checkbox"
                          checked={
                            (routeStops.data?.stops.length ?? 0) > 0 &&
                            (routeStops.data?.stops ?? []).every((stop) => selected.has(stop.pk))
                          }
                          onChange={(event) =>
                            setSelected(
                              event.target.checked
                                ? new Set((routeStops.data?.stops ?? []).map((stop) => stop.pk))
                                : new Set(),
                            )
                          }
                          aria-label="この路線の停留所をすべて選択"
                        />
                      </th>
                      <th className="w-10 px-2 py-1">順</th>
                      <th className="px-2 py-1">停留所</th>
                      <th className="px-2 py-1">ゾーン</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(routeStops.data?.stops ?? []).map((stop) => (
                      <tr key={stop.pk} className="border-t border-slate-100 dark:border-slate-800">
                        <td className="px-2 py-1">
                          <input
                            type="checkbox"
                            checked={selected.has(stop.pk)}
                            onChange={() =>
                              setSelected((previous) => {
                                const next = new Set(previous);
                                if (next.has(stop.pk)) next.delete(stop.pk);
                                else next.add(stop.pk);
                                return next;
                              })
                            }
                            aria-label="この停留所を選択"
                          />
                        </td>
                        <td className="px-2 py-1 tabular-nums text-slate-500 dark:text-slate-400">
                          {stop.sequence}
                        </td>
                        <td className="px-2 py-1">
                          {/* **名称を主に出す。** 名前が無い行だけ ID を出す（空欄にしない） */}
                          {stop.stop_name || stop.stop_id}
                          {showIds && stop.stop_name && (
                            <span className="ml-1 tabular-nums text-slate-500 dark:text-slate-400">
                              （{stop.stop_id}）
                            </span>
                          )}
                        </td>
                        <td className="px-2 py-1">
                          {stop.zone_id ? (
                            <span className="inline-flex items-center gap-1">
                              <span
                                aria-hidden
                                className="inline-block h-2.5 w-2.5 rounded-full"
                                style={{ backgroundColor: zoneColor(stop.zone_id) }}
                              />
                              {/* **`zone_id` を出さない。** 停留所ごとのゾーン方式では
                                  停留所コードそのものなので、表示名だけを出す */}
                              {stop.zone_label ?? stop.zone_id}
                            </span>
                          ) : (
                            <span className="text-slate-400">（未設定）</span>
                          )}
                        </td>
                      </tr>
                    ))}
                    {routeStops.isPending && <SkeletonRows rows={3} columns={4} />}
                    {!routeStops.isPending &&
                      (routeStops.data?.stops.length ?? 0) === 0 && (
                        <tr>
                          <td colSpan={4} className="px-2 py-4 text-center text-slate-500">
                            この路線に停車する停留所がありません（便が無い路線です）。
                          </td>
                        </tr>
                      )}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </section>

      {/* --- 2. 運賃表 ---------------------------------------------------- */}
      <section className="rounded border border-slate-200 p-3 dark:border-slate-800">
        <h2 className="text-sm font-semibold">
          2. ゾーン間の運賃
          {setup.data?.route_pk !== null && setup.data?.route_pk !== undefined && (
            <span className="ml-1 text-xs font-normal text-slate-500 dark:text-slate-400">
              （
              {routeOptions.find((route) => route.pk === setup.data?.route_pk)?.label ?? "この路線"}{" "}
              のみ）
            </span>
          )}
        </h2>
        {/* **路線で絞ると、他の路線の事情で上限に当たらなくなる。** 複数路線が
            それぞれ独自のゾーンを作ると、Dataset 全体では上限（40）を超えて
            表が出せなくなることがある（1 路線あたりは 20〜30 でも合計で超える） */}
        {setup.data?.route_pk !== null && setup.data?.route_pk !== undefined && (
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            この路線に絞って表示しています。設定もこの路線の規則として書きます
            （他の路線の運賃表は変わりません）。
          </p>
        )}

        {zones.length === 0 ? (
          <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
            まだゾーンがありません。上で停留所にゾーンを付けると、ここに表が出ます。
          </p>
        ) : setup.data && !setup.data.matrix_editable ? (
          /* **表を描かない。** ゾーンが停留所と同じ数だけあるデータ（対キロ制）
             では、ゾーン × ゾーンの表は 100 万個の入力欄になる */
          <div className="mt-1 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
            <p>
              {setup.data.route_pk !== null ? "この路線は" : "このデータは"}ゾーンが{" "}
              <strong>{setup.data.zone_count.toLocaleString()} 件</strong>、ゾーン規則が{" "}
              <strong>{setup.data.zone_rule_count.toLocaleString()} 件</strong> あります。 ゾーン ×
              ゾーンの表で扱えるのは {setup.data.matrix_zone_limit} ゾーンまでです。
              {setup.data.route_pk === null && "（路線を選ぶと、その路線ぶんだけで判定できます）"}
            </p>
            <p className="mt-1">
              <strong>入力はゾーン単位です</strong>が、このデータは
              <strong>
                取り込み時に停留所ごとにゾーンが振られています
              </strong>（対キロ制のフィードは <code>stops.zone_id</code>{" "}
              に停留所コードを入れます）。そのため、ゾーンの一覧が 停留所の一覧のように見えます。
            </p>
            <p className="mt-1">
              ゾーン制にするなら、いまのゾーンを外して
              <strong>数件のゾーンにまとめ直します</strong>（上の地図で路線ごとに付け直せます）。
              対キロ制のまま使うなら、この画面では編集しません —{" "}
              <Link
                to={`/datasets/${datasetId}/fares/distance`}
                className="font-medium text-sky-700 underline hover:no-underline dark:text-sky-400"
              >
                専用画面（対キロ制・距離帯）
              </Link>
              で設定します。
            </p>
            {/* **やり直せる出口を置く。** まとめ直すには白紙に戻せる必要がある */}
            <button
              type="button"
              disabled={reason !== null || clearZones.isPending}
              onClick={() => {
                const rules = setup.data?.zone_rule_count ?? 0;
                const message =
                  rules > 0
                    ? `ゾーンを全部外し、ゾーンを使う運賃規則 ${rules.toLocaleString()} 件も消します。元に戻せません。`
                    : "ゾーンを全部外します。元に戻せません。";
                if (window.confirm(message)) clearZones.mutate(rules > 0);
              }}
              title={reason ?? "ゾーンを白紙に戻して、まとめ直します"}
              className="mt-2 rounded border border-amber-500 px-2 py-1 disabled:opacity-50"
            >
              {clearZones.isPending ? "解除中…" : "ゾーンを全部外してやり直す"}
            </button>
          </div>
        ) : (
          <>
            <label className="mt-1 flex items-center gap-1 text-xs">
              <input
                type="checkbox"
                checked={symmetric}
                onChange={(event) => setSymmetric(event.target.checked)}
              />
              往復を同額にする（A→B を入れたら B→A にも同じ額を入れる）
            </label>

            {/* --- 一括で埋める（紙の運賃表は同じ金額が大半を占める）--------- */}
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
              <label className="flex items-center gap-1">
                一括入力
                <input
                  value={fillValue}
                  onChange={(event) => setFillValue(event.target.value)}
                  inputMode="decimal"
                  placeholder="200"
                  className="w-20 rounded border border-slate-300 px-1 py-0.5 text-right tabular-nums dark:border-slate-700 dark:bg-slate-900"
                />
                円
              </label>
              <button
                type="button"
                onClick={fillAll}
                disabled={!fillValid || reason !== null}
                title="全マスをこの金額で埋めます（違うマスはあとで直します）"
                className="rounded border border-slate-300 px-2 py-1 disabled:opacity-50 dark:border-slate-700"
              >
                全マスを埋める
              </button>
              <span className="text-slate-500 dark:text-slate-400">
                行の「＝」で、その行（{symmetric && "・対称なら列も"}）を一括入力の金額で埋めます。
              </span>
            </div>

            <div className="mt-2 overflow-x-auto">
              <table className="text-xs">
                <thead>
                  <tr>
                    <th className="px-2 py-1 text-left text-slate-500 dark:text-slate-400">
                      出発 ＼ 到着
                    </th>
                    {zones.map((zone) => (
                      <th key={zone.zoneId} className="px-2 py-1 text-center">
                        {zone.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {zones.map((origin) => (
                    <tr key={origin.zoneId}>
                      <th className="px-2 py-1 text-left font-medium">
                        <span className="flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => fillRow(origin.zoneId)}
                            disabled={!fillValid || reason !== null}
                            title={`${origin.label} の行を一括入力の金額で埋めます`}
                            aria-label={`${origin.label} の行を埋める`}
                            className="rounded border border-slate-300 px-1 text-[10px] font-normal disabled:opacity-40 dark:border-slate-700"
                          >
                            ＝
                          </button>
                          {origin.label}
                        </span>
                      </th>
                      {zones.map((destination) => (
                        <td key={destination.zoneId} className="px-1 py-1">
                          <input
                            value={priceOf(origin.zoneId, destination.zoneId)}
                            onChange={(event) =>
                              setPrice(origin.zoneId, destination.zoneId, event.target.value)
                            }
                            disabled={reason !== null}
                            inputMode="decimal"
                            placeholder="—"
                            aria-label={`${origin.label} から ${destination.label} の運賃`}
                            className="w-16 rounded border border-slate-300 px-1 py-0.5 text-right tabular-nums disabled:opacity-60 dark:border-slate-700 dark:bg-slate-900"
                          />
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* --- 何が起きるか（要件16）------------------------------------ */}
            {plan && (
              <div className="mt-3 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
                <p>
                  {plan.pairs} 組 / 金額 {plan.fares.length} 種（
                  {plan.fares.map((fare) => fare.price).join("、")}）を
                  {plan.route_pk !== null ? "この路線の規則として" : ""}設定します。
                </p>
                {plan.replaced_zone_rules > 0 && (
                  <p className="mt-1">
                    {plan.route_pk !== null ? "この路線の" : "いまの"}ゾーン規則{" "}
                    {plan.replaced_zone_rules} 件を作り直します。
                  </p>
                )}
                {plan.removed_other_rules > 0 && (
                  <p className="mt-1">
                    ゾーン以外の規則（
                    {plan.route_pk !== null ? "この路線の均一運賃" : "路線ごと"}）
                    {plan.removed_other_rules} 件も消えます。
                  </p>
                )}
                {/* **路線で絞っていないときだけ出す。** 絞っているときは
                    他路線の規則には触らない（消えるのはこの路線の分だけ） */}
                {plan.route_pk === null && plan.removed_route_zone_rules > 0 && (
                  <p className="mt-1">
                    路線を指定して入れた運賃表（他路線ぶんのゾーン規則）
                    {plan.removed_route_zone_rules} 件も消えます。
                  </p>
                )}
                {plan.removed_fares.length > 0 && (
                  <p className="mt-1">消える運賃: {plan.removed_fares.join("、")}</p>
                )}
                {plan.stops_without_zone > 0 && (
                  <p className="mt-1">
                    ゾーンが付いていないのりばが {plan.stops_without_zone} 件残っています。
                  </p>
                )}
              </div>
            )}

            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => preview.mutate()}
                disabled={entries.length === 0 || reason !== null || preview.isPending}
                className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                {preview.isPending ? "確認中…" : "変更内容を確認"}
              </button>
              <button
                type="button"
                onClick={() => apply.mutate()}
                disabled={plan === null || reason !== null || apply.isPending}
                title={plan === null ? "先に「変更内容を確認」を押してください" : undefined}
                className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {apply.isPending ? "設定中…" : `${entries.length} 組を設定する`}
              </button>
              {reason && (
                <span className="text-xs text-slate-500 dark:text-slate-400">{reason}</span>
              )}
            </div>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              空欄の組は作りません（運賃が無い区間として残ります）。同じ金額の組は
              <code className="mx-1">fare_attributes</code>を 1 行にまとめます。
            </p>
          </>
        )}
      </section>
    </div>
  );
}
