import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { DATASET_STATUS_BADGES, DATASET_STATUS_LABELS } from "./datasetStatus";
import { useDatasetSummary, useDatasets } from "./useDatasets";
import { Icon } from "../../components/Icon";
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
      <span className="text-sm text-[var(--state-error-text)]">
        Dataset #{datasetId}
      </span>
    );
  }

  const dataset = summary.data.dataset;
  const items = (siblings.data?.items ?? [])
    .slice()
    .sort((a, b) => b.id - a.id);

  return (
    <div ref={boxRef} className="relative flex min-w-0 items-center gap-2">
      {dataset.project && (
        <>
          <Link
            to={`/projects/${dataset.project.id}`}
            className="hidden min-w-0 flex-col rounded px-2 py-1 leading-tight hover:bg-[var(--ui-surface-subtle)] sm:flex"
            title="プロジェクトを開く"
          >
            <span className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ui-text-muted)]">
              プロジェクト
            </span>
            <span className="max-w-36 truncate text-xs font-medium">{dataset.project.name}</span>
          </Link>
          <span aria-hidden className="text-[var(--ui-disabled-text)]">/</span>
        </>
      )}
      <button
        type="button"
        onClick={() => setOpen((current) => !current)}
        aria-expanded={open}
        aria-label={`データセットを切り替える（現在: ${dataset.name}）`}
        className="flex max-w-xs min-w-0 items-center gap-1.5 rounded px-2 py-1 text-left hover:bg-[var(--ui-surface-subtle)]"
      >
        <span className="flex min-w-0 flex-col leading-tight">
          <span className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ui-text-muted)]">
            データセット
          </span>
          <span className="flex min-w-0 items-center gap-1.5">
            <span className="truncate text-sm font-medium">{dataset.name}</span>
            <span
              className={`shrink-0 ${
                DATASET_STATUS_BADGES[dataset.status] ??
                DATASET_STATUS_BADGES.created
              }`}
            >
              {DATASET_STATUS_LABELS[dataset.status] ?? dataset.status}
            </span>
          </span>
        </span>
        <Icon name="chevronDown" size={14} className="text-[var(--ui-text-muted)]" />
      </button>

      {open && (
        <div className="absolute left-0 top-full z-30 mt-2 w-72 rounded-[var(--radius-card)] border border-[var(--ui-border)] bg-[var(--ui-surface)] py-1 shadow-[var(--ui-shadow-overlay)]">
          <p className="px-3 py-1 text-xs font-semibold text-[var(--ui-text-muted)]">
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
                  className={`flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-[var(--ui-surface-subtle)] ${
                    item.id === datasetId
                      ? "bg-[var(--ui-accent-soft)] font-medium text-[var(--ui-accent)]"
                      : ""
                  }`}
                >
                  <span className="truncate">{item.name}</span>
                  <span
                    className={`ml-auto shrink-0 ${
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
              className="mt-1 block border-t border-[var(--ui-border)] px-3 py-1.5 text-xs text-[var(--ui-accent)] hover:underline"
            >
              Project の Dataset 一覧・新規作成へ
            </Link>
          )}
        </div>
      )}
    </div>
  );
}
