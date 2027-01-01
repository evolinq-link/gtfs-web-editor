import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { TableRow } from "../../api/types";
import { useI18n } from "../../i18n/context";
import type { MessageKey } from "../../i18n/context";
import { queryKeys } from "../../lib/queryKeys";

/**
 * バス停時刻表・マイ時刻表の右上に出す「出力日 / 改正日」。
 *
 * PDF（`app/gtfs/writer/timetable_pdf.py`）の右上に刷る2行と同じものを画面にも
 * 出す。「掲示物と同じ形で見せ、そのまま PDF にできるようにする」という
 * 両ページの方針に合わせ、ダウンロード前に何が刷られるかを確認できるようにする。
 *
 * **改正日は `feed_info.txt` の `feed_version` をそのまま出す。** 日付とは
 * 限らない自由入力（事業者が「2026年4月ダイヤ改正」のように運用することが
 * 多い）なので、日付として解釈・整形しない。
 */
function todayLabel(): string {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${year}/${month}/${day}`;
}

export function TimetableDatesHeader({
  namespace,
  datasetId,
}: {
  namespace: "stopTimetable" | "myTimetable";
  datasetId: number;
}) {
  const { t } = useI18n();

  const feedInfo = useQuery({
    queryKey: queryKeys.table(datasetId, "feed_info", { page_size: 1 }),
    queryFn: () =>
      api.get<{ items: TableRow[] }>(`/api/datasets/${datasetId}/feed-info`, {
        query: { page_size: 1 },
      }),
    enabled: Number.isFinite(datasetId),
  });

  const feedVersion = feedInfo.data?.items[0]?.feed_version;
  const revisionLabel =
    typeof feedVersion === "string" && feedVersion !== "" ? feedVersion : null;

  return (
    <div className="shrink-0 text-right text-xs text-slate-500 dark:text-slate-400">
      <p>
        {t(`${namespace}.generatedOn` as MessageKey)}: {todayLabel()}
      </p>
      <p>
        {t(`${namespace}.revisionDate` as MessageKey)}:{" "}
        {revisionLabel ?? t(`${namespace}.revisionDateUnset` as MessageKey)}
      </p>
    </div>
  );
}

export default TimetableDatesHeader;
