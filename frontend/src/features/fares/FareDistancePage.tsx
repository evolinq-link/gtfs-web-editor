import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { FilterableSelect } from "../../components/FilterableSelect";
import { QueryError } from "../../components/QueryError";
import { BlockSkeleton, ListSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { disabledReason } from "../../lib/permissionReason";
import { useDatasetSummary } from "../datasets/useDatasets";
import { useAllTableRows } from "../tables/useTableData";
import { FareDistanceMatrix, MATRIX_STOP_LIMIT } from "./FareDistanceMatrix";
import { RouteFareList } from "./RouteFareList";

/**
 * 対キロ制（距離帯）運賃（UI 設計 13章 / 対キロ制 A: 距離帯の直接入力）。
 *
 * **対キロ制とゾーン制は別物ではなく、ゾーンが細かいか粗いかの違いである。**
 * ここは 1 停留所 = 1 ゾーンとして機械が管理し（`FareZonesPage` の per_stop
 * 取り込みと同じ考え方）、区分は「この距離まで何円」という距離帯の表として
 * 入れる。距離は Shape 上の乗車距離を優先し、無ければ停留所間の直線距離で
 * 近似する（`any_approximate` で分かる）。
 */
interface RouteStop {
  pk: number;
  stop_id: string;
  stop_name: string | null;
  sequence: number;
}

interface DistanceEntry {
  origin_id: string;
  destination_id: string;
  price: string;
  distance_m: number;
  approximate: boolean;
}

interface DistancePlan {
  route: { pk: number; route_id: string; name?: string };
  pairs: number;
  prices: string[];
  max_distance_m: number;
  has_shape_distance: boolean;
  any_approximate: boolean;
  truncated: boolean;
  entries: DistanceEntry[];
}

interface DistanceApplyResult {
  route: { pk: number; route_id: string };
  mode: string;
  assigned_stops: number;
  pairs: number;
  fares: { fare_id: string; price: string }[];
  removed_rules: number;
  has_shape_distance: boolean;
  any_approximate: boolean;
}

interface Band {
  key: number;
  maxKm: string;
  price: string;
}

let nextBandKey = 0;
function makeBand(maxKm: string, price: string): Band {
  return { key: nextBandKey++, maxKm, price };
}

/** 一覧の値を表示用の文字にする（参照展開が来ても `[object Object]` にしない）。 */
function cellText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

/** その区分に何組が入るか（表示のみ。判定そのものはサーバと同じ「最後の区分を超えたら最後の区分」）。 */
function bandCounts(entries: DistanceEntry[], bands: { maxM: number }[]): number[] {
  const counts = bands.map(() => 0);
  for (const entry of entries) {
    let index = bands.findIndex((band) => entry.distance_m <= band.maxM);
    if (index === -1) index = bands.length - 1;
    if (index >= 0) counts[index] = (counts[index] ?? 0) + 1;
  }
  return counts;
}

export function FareDistancePage() {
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

  const [routePk, setRoutePk] = useState<number | "">("");
  const [bands, setBands] = useState<Band[]>([makeBand("3", "200"), makeBand("6", "250")]);
  const [plan, setPlan] = useState<DistancePlan | null>(null);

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

  const routeStops = useQuery({
    queryKey: ["dataset", datasetId, "fares", "routeStops", routePk],
    queryFn: () =>
      api.get<{ route: { pk: number; name: string }; stops: RouteStop[] }>(
        `/api/datasets/${datasetId}/fares/zones/route-stops`,
        { query: { route_pk: routePk } },
      ),
    enabled: routePk !== "",
  });

  const bandsValid =
    bands.length > 0 &&
    bands.every((band) => /^\d+(\.\d+)?$/.test(band.price.trim())) &&
    bands.every((band, index) => {
      const km = Number(band.maxKm);
      if (!Number.isFinite(km) || km <= 0) return false;
      const previous = index > 0 ? Number(bands[index - 1]?.maxKm) : 0;
      return km > previous;
    });

  const updateBand = (key: number, patch: Partial<Band>) => {
    setPlan(null);
    setBands((previous) => previous.map((band) => (band.key === key ? { ...band, ...patch } : band)));
  };

  const addBand = () => {
    setPlan(null);
    setBands((previous) => {
      const last = previous[previous.length - 1];
      const nextKm = last ? String((Number(last.maxKm) || 0) + 3) : "3";
      return [...previous, makeBand(nextKm, last?.price ?? "200")];
    });
  };

  const removeBand = (key: number) => {
    setPlan(null);
    setBands((previous) => previous.filter((band) => band.key !== key));
  };

  const body = () => ({
    route_pk: routePk,
    bands: bands.map((band) => ({ max_km: Number(band.maxKm), price: band.price.trim() })),
  });

  const preview = useMutation({
    mutationFn: () => api.post<DistancePlan>(`/api/datasets/${datasetId}/fares/distance/preview`, body()),
    onSuccess: (result) => setPlan(result),
    onError: (error) => {
      setPlan(null);
      toast.showError(error);
    },
  });

  const apply = useMutation({
    mutationFn: () => api.post<DistanceApplyResult>(`/api/datasets/${datasetId}/fares/distance/apply`, body()),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      setPlan(null);
      toast.showSuccess(
        "対キロ制の運賃を設定しました",
        `停留所 ${result.assigned_stops} 件 / 組 ${result.pairs} 件 / 金額 ${result.fares.length} 種`,
      );
    },
    onError: (error) => toast.showError(error),
  });

  const counts = useMemo(() => {
    if (!plan) return [];
    const parsed = bands.map((band) => ({ maxM: Number(band.maxKm) * 1000 }));
    return bandCounts(plan.entries, parsed);
  }, [plan, bands]);

  if (datasetSummary.isPending) {
    return (
      <div className="max-w-3xl space-y-4">
        <BlockSkeleton lines={5} label="Dataset を読み込み中…" />
      </div>
    );
  }

  if (datasetSummary.isError) {
    return (
      <QueryError
        message="Dataset を取得できませんでした。"
        error={datasetSummary.error}
        onRetry={() => void datasetSummary.refetch()}
      />
    );
  }

  return (
    <div className="max-w-3xl space-y-4">
      <header>
        <h1 className="text-lg font-semibold">対キロ制（距離帯）運賃</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          「この距離まで何円」という区分の表から、路線の停留所間の運賃を作ります。
          <Link
            to={`/datasets/${datasetId}/fares`}
            className="ml-2 text-sky-700 hover:underline dark:text-sky-400"
          >
            運賃の入口へ戻る
          </Link>
        </p>
      </header>

      {/* --- 路線を選ぶ ------------------------------------------------------ */}
      <section className="rounded border border-slate-200 p-3 dark:border-slate-800">
        <h2 className="text-sm font-semibold">1. 路線を選ぶ</h2>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          距離はこの路線の停留所の停車順から求めます。
          <strong>1 停留所 = 1 ゾーン</strong>として機械が管理するので、ゾーンの名前は
          考えなくてよい（貼り付け表の「停留所ごと」取り込みと同じ考え方）。
        </p>
        <label className="mt-2 flex items-center gap-1 text-xs">
          路線
          <FilterableSelect
            className="w-48"
            ariaLabel="路線"
            allLabel="路線を選ぶ"
            value={routePk}
            onChange={(next) => {
              setRoutePk(next === "" ? "" : Number(next));
              setPlan(null);
            }}
            options={routeOptions.map((route) => ({ value: route.pk, label: route.label }))}
          />
        </label>
        {routePk !== "" && routeStops.isPending && (
          <div className="mt-2">
            <ListSkeleton rows={3} label="路線の停留所を読み込み中…" />
          </div>
        )}
        {routePk !== "" && !routeStops.isPending && (
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            {routeStops.data?.stops.length ?? 0} 停留所（
            {(routeStops.data?.stops.length ?? 0) > 1
              ? `乗れる組は最大 ${((routeStops.data?.stops.length ?? 0) * ((routeStops.data?.stops.length ?? 0) - 1)) / 2} 組`
              : "停車順"}
            ）
          </p>
        )}
      </section>

      {routePk !== "" && (
        <>
          {/* --- 距離帯 -------------------------------------------------------- */}
          <section className="rounded border border-slate-200 p-3 dark:border-slate-800">
            <h2 className="text-sm font-semibold">2. 距離帯</h2>
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
              距離の昇順で区分を並べます。<strong>最後の区分を超えた距離は、最後の区分の金額</strong>
              になります（区分は路線の最長区間まで必ず覆う必要はありません）。
            </p>

            <div className="mt-2 space-y-1">
              {bands.map((band, index) => (
                <div key={band.key} className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="w-16 text-right text-slate-500 dark:text-slate-400">
                    {index === 0 ? "0km" : `${bands[index - 1]?.maxKm || 0}km`} 〜
                  </span>
                  <input
                    value={band.maxKm}
                    onChange={(event) => updateBand(band.key, { maxKm: event.target.value })}
                    inputMode="decimal"
                    aria-label={`区分 ${index + 1} の上限距離（km）`}
                    className="w-16 rounded border border-slate-300 px-1 py-0.5 text-right tabular-nums dark:border-slate-700 dark:bg-slate-900"
                  />
                  <span className="text-slate-500 dark:text-slate-400">km まで</span>
                  <input
                    value={band.price}
                    onChange={(event) => updateBand(band.key, { price: event.target.value })}
                    inputMode="decimal"
                    aria-label={`区分 ${index + 1} の金額`}
                    className="w-20 rounded border border-slate-300 px-1 py-0.5 text-right tabular-nums dark:border-slate-700 dark:bg-slate-900"
                  />
                  <span className="text-slate-500 dark:text-slate-400">円</span>
                  {plan && (
                    <span className="text-slate-400 dark:text-slate-500">
                      （{(counts[index] ?? 0).toLocaleString()} 組）
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() => removeBand(band.key)}
                    disabled={bands.length <= 1}
                    aria-label={`区分 ${index + 1} を削除`}
                    className="rounded border border-slate-300 px-1.5 text-slate-500 disabled:opacity-40 dark:border-slate-700"
                  >
                    −
                  </button>
                </div>
              ))}
            </div>

            <button
              type="button"
              onClick={addBand}
              className="mt-2 rounded border border-slate-300 px-2 py-1 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              ＋ 区分を追加
            </button>

            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => preview.mutate()}
                disabled={!bandsValid || preview.isPending}
                className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                {preview.isPending ? "計算中…" : "距離を計算して確認"}
              </button>
              <button
                type="button"
                onClick={() => apply.mutate()}
                disabled={plan === null || reason !== null || apply.isPending}
                title={plan === null ? "先に「距離を計算して確認」を押してください" : (reason ?? undefined)}
                className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {apply.isPending ? "設定中…" : "この内容で設定する"}
              </button>
              {reason && <span className="text-xs text-slate-500 dark:text-slate-400">{reason}</span>}
            </div>

            {plan && (
              <div className="mt-3 rounded border border-sky-200 bg-sky-50 p-2 text-xs dark:border-sky-900 dark:bg-sky-950">
                <p>
                  <strong>{plan.pairs.toLocaleString()} 組</strong>{" / 金額 "}
                  {plan.prices.join("、")} 円{" / 最長 "}
                  {(plan.max_distance_m / 1000).toFixed(1)} km
                </p>
                <p className="mt-1 text-slate-600 dark:text-slate-300">
                  {plan.has_shape_distance
                    ? "形状（道なり）を優先して距離を求めています。"
                    : "この路線には使える形状が無いため、直線距離で近似しています。"}
                  {plan.any_approximate &&
                    " 一部（または全部）は停留所間の直線距離による近似です。"}
                </p>
                {plan.truncated && (
                  <p className="mt-1 text-amber-800 dark:text-amber-300">
                    組が多いため、区分ごとの件数は先頭のみで数えています。
                  </p>
                )}
              </div>
            )}
          </section>

          {/* --- 確認は運賃で見せる（ゾーン運賃と同じ「出発 × 到着」の表）---------- */}
          <section className="rounded border border-slate-200 p-3 dark:border-slate-800">
            <h2 className="text-sm font-semibold">3. いまの運賃を確認する</h2>
            {(routeStops.data?.stops.length ?? 0) > MATRIX_STOP_LIMIT ? (
              <div className="mt-2">
                <p className="mb-1 text-xs text-slate-500 dark:text-slate-400">
                  停留所が {MATRIX_STOP_LIMIT} を超えるため、表ではなく一覧で確認します。
                </p>
                <RouteFareList datasetId={datasetId} routePk={routePk} />
              </div>
            ) : (
              <>
                <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                  出発（行）× 到着（列）の表です。「―」は乗れない組（同じ停留所・停車順で
                  後ろ→前）、<span className="text-amber-700 dark:text-amber-400">未設定</span>
                  は乗れるのに運賃が引けない組です。
                </p>
                <div className="mt-2">
                  <FareDistanceMatrix
                    datasetId={datasetId}
                    routePk={routePk}
                    stops={routeStops.data?.stops ?? []}
                  />
                </div>
              </>
            )}
          </section>
        </>
      )}
    </div>
  );
}
