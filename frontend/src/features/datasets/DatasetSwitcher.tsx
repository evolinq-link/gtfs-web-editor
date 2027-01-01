import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { DATASET_STATUS_BADGES, DATASET_STATUS_LABELS } from "./datasetStatus";
import { useDatasetSummary, useDatasets } from "./useDatasets";
import { Skeleton } from "../../components/Skeleton";

/**
 * ヘッダの Dataset セレクタ（UI 設計 4章 S-02）。
 *
 * **常に「どの Dataset を編集しているか」を見せる。** Dataset を跨いだ
 * 誤編集がこのシステム最大の事故なので、画面のどこにいても対象が読める
 * ようにする（設計書どおりだが、これまで実装されていなかった）。
 *
 * `/datasets/:ds/...` の配下でだけ `AppShell` から出す。同じ Project の
 * 他 Dataset へワンクリックで移れるので、改正のたびに新しい Dataset を
 * 作る運用（`CopyDatasetDialog`）でも「今どれを見ているか」を見失わない。
 */
export function DatasetSwitcher({ datasetId }: { datasetId: number }) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  const summary = useDatasetSummary(datasetId);
  const projectId = summary.data?.dataset.project?.id;
  const siblings = useDatasets({ projectId, pageSize: 100 });

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(event.target as Node))
        setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  if (summary.isPending) {
    return (
      <span role="status" className="inline-flex items-center">
        <span className="sr-only">Dataset を読み込み中…</span>
        <Skeleton className="h-7 w-40" />
      </span>
    );
  }
  if (summary.isError || !summary.data) {
    return (
      <span className="text-sm text-rose-600 dark:text-rose-400">
        Dataset #{datasetId}
      </span>
    );
  }

  const dataset = summary.data.dataset;
  const items = (siblings.data?.items ?? [])
    .slice()
    .sort((a, b) => b.id - a.id);

  return (
    <div ref={boxRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((current) => !current)}
        aria-expanded={open}
        className="flex max-w-xs items-center gap-1 rounded px-2 py-1 text-sm hover:bg-slate-50 dark:hover:bg-slate-800"
      >
        <span className="flex min-w-0 items-baseline gap-1">
          {dataset.project && (
            <span className="shrink-0 text-slate-500 dark:text-slate-400">
              {dataset.project.name} /
            </span>
          )}
          <span className="truncate font-medium">{dataset.name}</span>
        </span>
        <span
          className={`shrink-0 rounded px-1 py-0.5 text-[10px] ${
            DATASET_STATUS_BADGES[dataset.status] ??
            DATASET_STATUS_BADGES.created
          }`}
        >
          {DATASET_STATUS_LABELS[dataset.status] ?? dataset.status}
        </span>
        <span className="shrink-0 text-slate-400">▾</span>
      </button>

      {open && (
        <div className="absolute left-0 top-full z-20 mt-1 w-72 rounded-md border border-slate-200 bg-white py-1 shadow-md dark:border-slate-700 dark:bg-slate-900">
          <p className="px-3 py-1 text-xs font-medium text-slate-500 dark:text-slate-400">
            {dataset.project?.name ?? "この Project"} の Dataset
          </p>
          <ul className="max-h-72 overflow-y-auto">
            {items.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => {
                    setOpen(false);
                    void navigate(`/datasets/${item.id}`);
                  }}
                  className={`flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-slate-50 dark:hover:bg-slate-800 ${
                    item.id === datasetId
                      ? "bg-slate-50 font-medium dark:bg-slate-800"
                      : ""
                  }`}
                >
                  <span className="truncate">{item.name}</span>
                  <span
                    className={`ml-auto shrink-0 rounded px-1 py-0.5 text-[10px] ${
                      DATASET_STATUS_BADGES[item.status] ??
                      DATASET_STATUS_BADGES.created
                    }`}
                  >
                    {DATASET_STATUS_LABELS[item.status] ?? item.status}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {dataset.project && (
            <Link
              to={`/projects/${dataset.project.id}`}
              onClick={() => setOpen(false)}
              className="mt-1 block border-t border-slate-200 px-3 py-1.5 text-xs text-sky-700 hover:underline dark:border-slate-700 dark:text-sky-400"
            >
              Project の Dataset 一覧・新規作成へ
            </Link>
          )}
        </div>
      )}
    </div>
  );
}
