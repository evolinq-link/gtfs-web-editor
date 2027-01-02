import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { QueryError } from "../../components/QueryError";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { disabledReason } from "../../lib/permissionReason";
import { useDatasetSummary } from "../datasets/useDatasets";
import { useAllTableRows } from "../tables/useTableData";

/**
 * 運賃の設定（UI 設計 13章）。
 *
 * **方式ごとに入力の形がまったく違う。** 汎用の表で `fare_attributes` /
 * `fare_rules` を 1 行ずつ入れさせると、均一運賃なら 1 行で済むところに路線ぶんの
 * 規則を手で足させ、ゾーン制ならゾーンの組を頭の中で数え上げさせることになる。
 *
 * ここは入口で、方式を選んで専用の画面へ入る。**いまどの方式に見えるかを先に
 * 出す** — GTFS に「均一運賃」と書く欄は無く、規則の形で決まるため、利用者が
 * 自分のデータの状態を確かめられないと切り替えが怖くて押せない。
 */
type Method = "none" | "flat" | "zone" | "mixed";

interface FareSummary {
  method: Method;
  fare_count: number;
  rule_count: number;
  zone_rule_count: number;
  route_rule_count: number;
  zones: { zone_id: string; label: string; stop_count: number }[];
  fares: {
    pk: number;
    fare_id: string;
    price: string;
    currency_type: string;
    payment_method: number;
    transfers: number | null;
  }[];
  flat: {
    price: string;
    currency_type: string;
    payment_method: number;
    transfers: number | null;
  } | null;
}

interface FlatPlan {
  fare_id: string;
  removed_fares: { fare_id: string; price: string }[];
  removed_rules: number;
  route_count: number;
  applies_to_all: boolean;
}

const METHOD_LABELS: Record<Method, string> = {
  none: "未設定",
  flat: "均一運賃",
  zone: "ゾーン制",
  mixed: "路線ごと / 区間ごと",
};

export function FaresPage() {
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

  const summary = useQuery({
    queryKey: ["dataset", datasetId, "fares", "summary"],
    queryFn: () => api.get<FareSummary>(`/api/datasets/${datasetId}/fares/summary`),
  });

  // --- 均一運賃の入力 --------------------------------------------------------
  const [price, setPrice] = useState("");
  const [paymentMethod, setPaymentMethod] = useState(0);
  const [unlimited, setUnlimited] = useState(true);
  const [transfers, setTransfers] = useState(0);
  const [scope, setScope] = useState<"all" | "routes">("all");
  const [routePks, setRoutePks] = useState<number[]>([]);
  const [routeFilter, setRouteFilter] = useState("");
  const [plan, setPlan] = useState<FlatPlan | null>(null);

  // 既にある値を初期値にする（打ち直させない）
  useEffect(() => {
    const flat = summary.data?.flat;
    if (!flat) return;
    setPrice(flat.price);
    setPaymentMethod(flat.payment_method);
    setUnlimited(flat.transfers === null);
    setTransfers(flat.transfers ?? 0);
  }, [summary.data?.flat]);

  const routes = useAllTableRows(datasetId, "routes", "routes");
  const routeOptions = useMemo(
    () =>
      (routes.data ?? []).map((row) => ({
        pk: row.pk,
        label:
          typeof row["route_long_name"] === "string" && row["route_long_name"]
            ? row["route_long_name"]
            : typeof row["route_short_name"] === "string" && row["route_short_name"]
              ? row["route_short_name"]
              : typeof row["route_id"] === "string"
                ? row["route_id"]
                : `#${row.pk}`,
      })),
    [routes.data],
  );
  const filteredRouteOptions = useMemo(() => {
    const normalized = routeFilter.trim().toLowerCase();
    if (!normalized) return routeOptions;
    return routeOptions.filter((route) => route.label.toLowerCase().includes(normalized));
  }, [routeOptions, routeFilter]);

  const body = () => ({
    price,
    payment_method: paymentMethod,
    transfers: unlimited ? null : transfers,
    route_pks: scope === "routes" ? routePks : null,
  });

  const preview = useMutation({
    mutationFn: () =>
      api.put<FlatPlan>(`/api/datasets/${datasetId}/fares/flat`, { ...body(), dry_run: true }),
    onSuccess: (result) => setPlan(result),
    onError: (error) => toast.showError(error),
  });

  const apply = useMutation({
    mutationFn: () =>
      api.put<{ created_rules: number; removed_rules: number }>(
        `/api/datasets/${datasetId}/fares/flat`,
        body(),
      ),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      setPlan(null);
      toast.showSuccess(
        "均一運賃を設定しました",
        `規則 ${result.created_rules} 件 / 消した規則 ${result.removed_rules} 件`,
      );
    },
    onError: (error) => toast.showError(error),
  });

  if (summary.isPending) {
    return (
      <div className="max-w-4xl space-y-4">
        <BlockSkeleton lines={5} label="運賃の設定を読み込み中…" />
      </div>
    );
  }

  if (summary.isError) {
    return (
      <div className="space-y-2">
        <QueryError
          message="運賃の設定を取得できませんでした。"
          error={summary.error}
          onRetry={() => void summary.refetch()}
        />
        <Link
          to={`/datasets/${datasetId}`}
          className="text-sm text-sky-700 hover:underline dark:text-sky-400"
        >
          Dataset の概要へ
        </Link>
      </div>
    );
  }

  const current = summary.data;
  const valid = /^\d+(\.\d+)?$/.test(price) && (scope === "all" || routePks.length > 0);

  return (
    <div className="max-w-4xl space-y-4">
      <header>
        <h1 className="text-lg font-semibold">運賃</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          方式を選んで設定します。保存先は GTFS のまま（
          <code>fare_attributes.txt</code> / <code>fare_rules.txt</code>）です。
        </p>
      </header>

      {/* --- いまの状態 ---------------------------------------------------- */}
      <section className="rounded border border-slate-200 p-3 text-sm dark:border-slate-800">
        <h2 className="text-xs font-semibold tracking-wide text-slate-500 dark:text-slate-400">
          いまの設定
        </h2>
        {current && (
          <>
            <p className="mt-1">
              <strong>{METHOD_LABELS[current.method]}</strong>
              <span className="ml-2 text-xs text-slate-500 dark:text-slate-400">
                運賃 {current.fare_count} 件 / 規則 {current.rule_count} 件
                {current.zone_rule_count > 0 && `（ゾーン規則 ${current.zone_rule_count} 件）`}
              </span>
            </p>
            {/* **方式は宣言ではなく形から読んでいる。** そう伝える */}
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              GTFS に「この feed は均一運賃」と書く欄はありません。規則の形（規則が無い /
              ゾーンを指す / 路線を指す）から判断しています。
            </p>
            {current.fares.length > 0 && (
              <ul className="mt-2 flex flex-wrap gap-1 text-xs">
                {current.fares.slice(0, 12).map((fare) => (
                  <li
                    key={fare.pk}
                    className="rounded bg-slate-100 px-1.5 py-0.5 tabular-nums dark:bg-slate-800"
                  >
                    {fare.price} {fare.currency_type}
                  </li>
                ))}
                {current.fares.length > 12 && (
                  <li className="px-1 text-slate-500">ほか {current.fares.length - 12} 件</li>
                )}
              </ul>
            )}
          </>
        )}
      </section>

      {/* --- 均一運賃 ------------------------------------------------------ */}
      <section className="rounded border border-slate-200 p-3 dark:border-slate-800">
        <h2 className="text-sm font-semibold">均一運賃（一律 200 円など）</h2>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          金額を 1 つ決めるだけです。<strong>規則を作らない</strong>
          設定にすると、GTFS では全便に適用されます（均一運賃の素直な表現）。
        </p>

        <div className="mt-3 flex flex-wrap items-end gap-3 text-sm">
          <label className="text-xs">
            <span className="block text-slate-600 dark:text-slate-300">金額</span>
            <input
              value={price}
              onChange={(event) => {
                setPrice(event.target.value);
                setPlan(null);
              }}
              inputMode="decimal"
              placeholder="200"
              className="mt-0.5 w-24 rounded border border-slate-300 px-2 py-1 text-right tabular-nums dark:border-slate-700 dark:bg-slate-900"
            />
          </label>
          <label className="text-xs">
            <span className="block text-slate-600 dark:text-slate-300">支払い</span>
            <select
              value={paymentMethod}
              onChange={(event) => {
                setPaymentMethod(Number(event.target.value));
                setPlan(null);
              }}
              className="mt-0.5 rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
            >
              <option value={0}>0. 乗車時に支払う</option>
              <option value={1}>1. 乗車前に支払う</option>
            </select>
          </label>
          <label className="flex items-center gap-1 text-xs">
            <input
              type="checkbox"
              checked={unlimited}
              onChange={(event) => {
                setUnlimited(event.target.checked);
                setPlan(null);
              }}
            />
            乗換は無制限
          </label>
          {!unlimited && (
            <label className="text-xs">
              <span className="block text-slate-600 dark:text-slate-300">乗換回数</span>
              <input
                type="number"
                min={0}
                value={transfers}
                onChange={(event) => {
                  setTransfers(Number(event.target.value));
                  setPlan(null);
                }}
                className="mt-0.5 w-20 rounded border border-slate-300 px-2 py-1 text-right dark:border-slate-700 dark:bg-slate-900"
              />
            </label>
          )}
        </div>

        {/* --- 適用範囲 ---------------------------------------------------- */}
        <fieldset className="mt-3 text-xs">
          <legend className="text-slate-600 dark:text-slate-300">適用範囲</legend>
          <div className="mt-1 flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-1">
              <input
                type="radio"
                name="fare-scope"
                checked={scope === "all"}
                onChange={() => {
                  setScope("all");
                  setPlan(null);
                }}
              />
              すべての便（規則を作らない）
            </label>
            <label className="flex items-center gap-1">
              <input
                type="radio"
                name="fare-scope"
                checked={scope === "routes"}
                onChange={() => {
                  setScope("routes");
                  setPlan(null);
                }}
              />
              選んだ路線だけ
            </label>
          </div>

          {scope === "routes" && (
            <div className="mt-2">
              <input
                type="text"
                value={routeFilter}
                onChange={(event) => setRouteFilter(event.target.value)}
                placeholder="路線名で絞り込む"
                className="w-full rounded border border-slate-300 px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
              />
              <div className="mt-1 max-h-40 overflow-y-auto rounded border border-slate-200 p-2 dark:border-slate-800">
                {filteredRouteOptions.map((route) => (
                  <label key={route.pk} className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={routePks.includes(route.pk)}
                      onChange={(event) => {
                        setRoutePks((previous) =>
                          event.target.checked
                            ? [...previous, route.pk]
                            : previous.filter((pk) => pk !== route.pk),
                        );
                        setPlan(null);
                      }}
                    />
                    {route.label}
                  </label>
                ))}
                {routeOptions.length === 0 && (
                  <p className="text-slate-500 dark:text-slate-400">路線がありません。</p>
                )}
                {routeOptions.length > 0 && filteredRouteOptions.length === 0 && (
                  <p className="text-slate-500 dark:text-slate-400">該当なし</p>
                )}
              </div>
            </div>
          )}
        </fieldset>

        {/* --- 何が起きるか（要件16）--------------------------------------- */}
        {plan && (
          <div className="mt-3 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
            <p>
              <strong>{plan.fare_id}</strong> を{" "}
              {plan.applies_to_all ? "すべての便" : `${plan.route_count} 路線`} に設定します。
            </p>
            {/* **消えるものを名指しで出す。** 件数だけでは何を失うか分からない */}
            {plan.removed_fares.length > 0 && (
              <p className="mt-1">
                消える運賃: {plan.removed_fares.map((item) => item.fare_id).join("、")}
              </p>
            )}
            {plan.removed_rules > 0 && (
              <p className="mt-1">
                いまある規則 {plan.removed_rules} 件を作り直します（古いゾーン規則が残ると、
                均一運賃のはずが「ゾーンの組だけ別料金」になります）。
              </p>
            )}
            {plan.removed_fares.length === 0 && plan.removed_rules === 0 && (
              <p className="mt-1">消えるものはありません。</p>
            )}
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => preview.mutate()}
            disabled={!valid || reason !== null || preview.isPending}
            title={reason ?? "設定すると何が変わるかを先に見ます"}
            className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            {preview.isPending ? "確認中…" : "変更内容を確認"}
          </button>
          <button
            type="button"
            onClick={() => apply.mutate()}
            disabled={!valid || reason !== null || plan === null || apply.isPending}
            title={plan === null ? "先に「変更内容を確認」を押してください" : (reason ?? undefined)}
            className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            {apply.isPending ? "設定中…" : "この内容で設定する"}
          </button>
          {reason && <span className="text-xs text-slate-500 dark:text-slate-400">{reason}</span>}
        </div>
      </section>

      {/* --- これから作る方式 ---------------------------------------------- */}
      <section className="rounded border border-dashed border-slate-300 p-3 text-sm dark:border-slate-700">
        <h2 className="text-sm font-semibold">ゾーン制・対キロ制</h2>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          <Link
            to={`/datasets/${datasetId}/fares/zones`}
            className="font-medium text-sky-700 underline hover:no-underline dark:text-sky-400"
          >
            ゾーン制運賃を設定する
          </Link>
          （エリア A → エリア B は 300 円）。
          <Link
            to={`/datasets/${datasetId}/fares/distance`}
            className="ml-1 font-medium text-sky-700 underline hover:no-underline dark:text-sky-400"
          >
            対キロ制（距離帯）運賃を設定する
          </Link>
          （この距離まで何円、という区分の表から作ります）。
          {current && current.zones.length > 0 && (
            <>
              {" "}
              このデータには既にゾーンが {current.zones.length} 件あります（
              {/* **`zone_id` を出さない。** 停留所ごとのゾーン方式では停留所コードの
                  ままなので、表示名（`label`）を使う */}
              {current.zones
                .slice(0, 5)
                .map((zone) => `${zone.label}: ${zone.stop_count} 停留所`)
                .join("、")}
              ）。
            </>
          )}
        </p>
      </section>
    </div>
  );
}
