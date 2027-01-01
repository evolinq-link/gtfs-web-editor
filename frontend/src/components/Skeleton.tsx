/**
 * 読み込み中の骨格表示。
 *
 * **取得中の「0 件」を見せない。** データがまだ無いことと取得中であることは
 * 違う。ここでは表・一覧・カード用のスケルトンを共通化し、画面ごとに
 * ばらばらな「読み込み中…」テキストを増やさない。
 */
export function Skeleton({ className = "" }: { className?: string }) {
  return <span aria-hidden className={`inline-block animate-pulse rounded bg-slate-200 dark:bg-slate-700 ${className}`} />;
}

/** 表の本体（tbody）に入れる骨格行。 */
export function SkeletonRows({
  rows = 6,
  columns = 6,
}: {
  rows?: number;
  columns?: number;
}) {
  return (
    <>
      {Array.from({ length: rows }, (_, rowIndex) => (
        <tr
          key={`skeleton-row-${rowIndex}`}
          className="border-b border-slate-100 last:border-0 dark:border-slate-800"
        >
          {Array.from({ length: columns }, (_, columnIndex) => (
            <td key={`skeleton-cell-${columnIndex}`} className="px-2 py-2">
              <Skeleton
                className={`h-4 ${
                  columnIndex === 0 ? "w-10" : columnIndex % 3 === 0 ? "w-16" : "w-full max-w-32"
                }`}
              />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

/** 表全体の骨格（列定義や行を待っている画面用）。 */
export function TableSkeleton({
  rows = 6,
  columns = 6,
  label = "読み込み中…",
}: {
  rows?: number;
  columns?: number;
  label?: string;
}) {
  return (
    <div role="status" aria-live="polite" className="rounded border border-slate-200 dark:border-slate-800">
      <span className="sr-only">{label}</span>
      <div className="space-y-2 p-3">
        <Skeleton className="h-5 w-1/3" />
        {Array.from({ length: rows }, (_, rowIndex) => (
          <div key={`skeleton-block-${rowIndex}`} className="grid gap-2" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
            {Array.from({ length: columns }, (_, columnIndex) => (
              <Skeleton key={`skeleton-block-cell-${columnIndex}`} className="h-4 w-full" />
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

/** 一覧・カード用の骨格。 */
export function ListSkeleton({
  rows = 4,
  label = "読み込み中…",
}: {
  rows?: number;
  label?: string;
}) {
  return (
    <div role="status" aria-live="polite" className="space-y-2">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={`list-skeleton-${index}`}
          className="flex items-center gap-3 rounded border border-slate-200 px-3 py-2.5 dark:border-slate-800"
        >
          <Skeleton className="h-4 w-1/3" />
          <Skeleton className="h-4 w-16" />
          <Skeleton className="ml-auto h-4 w-20" />
        </div>
      ))}
    </div>
  );
}

/** 文章・詳細パネル用の骨格。 */
export function BlockSkeleton({
  lines = 4,
  label = "読み込み中…",
}: {
  lines?: number;
  label?: string;
}) {
  return (
    <div role="status" aria-live="polite" className="space-y-2">
      <span className="sr-only">{label}</span>
      {Array.from({ length: lines }, (_, index) => (
        <Skeleton key={`block-skeleton-${index}`} className={`h-4 ${index === lines - 1 ? "w-2/3" : "w-full"}`} />
      ))}
    </div>
  );
}
