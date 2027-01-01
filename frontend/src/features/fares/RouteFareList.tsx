import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { ListSkeleton } from "../../components/Skeleton";

/**
 * この路線の運賃を、停留所名で確認する（UI 設計 13-4 / 13-5）。
 *
 * **確認は運賃で見せる。** 保存されているのは `zone_id`（停留所ごとのゾーン方式
 * では停留所コードそのもの）の組だが、利用者が確かめたいのは「黒部宇奈月温泉駅
 * → 寺坪はいくらか」であって、その内部値ではない。ゾーンの一覧だけを見せると、
 * 「これは停留所の一覧なのか」という混乱を生む（実際にそう聞かれた）。
 *
 * **運賃の抜けを件数で見せる。** 「乗れる組」（停車順で先→後の全ペア）のうち
 * 運賃が入っていないものを数える。次にどれだけ作業が残っているかは、ゾーンの
 * 未設定件数より「運賃が引けない組の数」で測るほうが実務に近い。
 *
 * **出すのは「乗れる組」（停車順で先→後）だけ。** 循環路線では「終点へ戻る組」
 * だけに運賃が入り、途中どうしの逆走には運賃が無い、という組み方が実データで
 * 見つかっている。ここに出ない組も `fare_rules` からは消えていない（ゾーン間の
 * 運賃表・GTFS Export には残る）— この一覧にだけ出さない（サーバ側で絞る）。
 *
 * 一覧は既定で畳む。231 組・3,540 組を毎回全展開すると、路線を選んだだけで
 * 大きな一覧を読ませることになるが、件数（総組数・抜け）は畳んでいても出す。
 */
interface RouteFares {
  route: { pk: number; name: string };
  total: number;
  truncated: boolean;
  limit: number;
  /** 停車順で先→後になる全ペア（「乗れる組」）の数。 */
  reachable_pairs: number;
  /** そのうち運賃が入っていない組の数。 */
  missing_pairs: number;
  entries: {
    origin_label: string | null;
    destination_label: string | null;
    price: string;
  }[];
}

export function RouteFareList({ datasetId, routePk }: { datasetId: number; routePk: number }) {
  const [open, setOpen] = useState(false);

  const fares = useQuery({
    queryKey: ["dataset", datasetId, "fares", "routeFares", routePk],
    queryFn: () =>
      api.get<RouteFares>(`/api/datasets/${datasetId}/fares/zones/route-fares`, {
        query: { route_pk: routePk },
      }),
  });

  return (
    <div className="text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setOpen((previous) => !previous)}
          className="flex items-center gap-1 text-sky-700 hover:underline dark:text-sky-400"
        >
          {open ? "▾" : "▸"} この路線の運賃を確認する
        </button>

        {/* **畳んでいても件数は出す。** 次にどれだけ作業が残っているかの手がかり */}
        {fares.data && (
          <span className="text-slate-500 dark:text-slate-400">
            {fares.data.total.toLocaleString()} 組
            {fares.data.missing_pairs > 0 ? (
              <span className="ml-1 text-amber-700 dark:text-amber-400">
                / 運賃が引けない組 {fares.data.missing_pairs.toLocaleString()} 件
              </span>
            ) : (
              fares.data.reachable_pairs > 0 && (
                <span className="ml-1 text-emerald-700 dark:text-emerald-400">
                  / 抜けなし（{fares.data.reachable_pairs.toLocaleString()} 組すべてに運賃あり）
                </span>
              )
            )}
          </span>
        )}
      </div>

      {open && (
        <div className="mt-1 rounded border border-slate-200 p-2 dark:border-slate-800">
          {fares.isPending && <ListSkeleton rows={4} label="運賃を読み込み中…" />}
          {fares.isError && (
            <p className="text-rose-700 dark:text-rose-400">取得できませんでした。</p>
          )}

          {fares.data && (
            <>
              {fares.data.total === 0 && (
                <p className="text-slate-600 dark:text-slate-300">まだ運賃がありません。</p>
              )}
              {fares.data.truncated && (
                <p className="text-amber-700 dark:text-amber-400">
                  組が多いため、先頭 {fares.data.limit.toLocaleString()} 件のみ表示しています。
                </p>
              )}
              {fares.data.entries.length > 0 && (
                <ul className="max-h-64 space-y-0.5 overflow-y-auto">
                  {fares.data.entries.map((entry, index) => (
                    <li key={index} className="tabular-nums">
                      {/* **停留所名で見せる。** ゾーン方式の内部値（停留所コード）ではない */}
                      {entry.origin_label ?? "（全ゾーン）"} →{" "}
                      {entry.destination_label ?? "（全ゾーン）"}
                      <span className="ml-1 font-medium">{entry.price} 円</span>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
