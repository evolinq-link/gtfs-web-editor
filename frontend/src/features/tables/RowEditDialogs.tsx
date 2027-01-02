import { useState } from "react";

import { ApiError } from "../../api/client";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { ListSkeleton } from "../../components/Skeleton";
import type { TableRow, TableSpec } from "../../api/types";
import { describeError } from "../../lib/errors";
import { rowLabel } from "./referenceValue";
import { useRowReferences } from "./useTableMutations";
import type { ReferenceCount } from "./useTableMutations";

/**
 * 編集で必要な 2 つのダイアログ。
 *
 *   - **409 衝突**（UI 設計 1-9）: 相手の値を見せて、上書き / 破棄を選ばせる
 *   - **削除確認**（UI 設計 1-6 / API 設計 1-8）: 何が消えるかを件数で示し、
 *     消してよいテーブルを利用者に**名指しさせる**
 */

// -----------------------------------------------------------------------------
interface ConflictDialogProps {
  open: boolean;
  spec: TableSpec;
  /** サーバが返した現在値（409 の details.current）。 */
  current: TableRow | null;
  /** 自分が保存しようとした値。 */
  attempted: Record<string, unknown>;
  onDiscard: () => void;
  onOverwrite: (currentVersion: number) => void;
  busy: boolean;
}

function displayValue(value: unknown): string {
  if (value === null || value === undefined) return "（なし）";
  if (typeof value === "string") return value || "（空）";
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

/**
 * 409 VERSION_CONFLICT のダイアログ（UI 設計 1-9）。
 *
 * **相手が入れた値を見せる。** 「変わっています」だけでは、上書きして
 * よいか判断できない。サーバは 409 に現在値全体を載せて返す契約なので
 * （API 設計 1-7）、再取得せずに差分を出せる。
 *
 * **「他の利用者」と決めつけない。** 版数のずれは、この画面を開いたまま
 * 別タブ・別画面（例: 運行日編集）で同じ行を触った場合にも起きる — 実際には
 * 本人しか触っていないのに「他の利用者が更新した」と表示すると誤解を招く。
 * 事実（読み込み時点より新しい）だけを伝える文言にする。
 */
export function ConflictDialog({
  open,
  spec,
  current,
  attempted,
  onDiscard,
  onOverwrite,
  busy,
}: ConflictDialogProps) {
  const changedColumns = Object.keys(attempted).filter((key) => key !== "version");
  const labelOf = (name: string) =>
    spec.columns.find((column) => column.name === name)?.label ?? name;

  return (
    <ConfirmDialog
      open={open}
      title="この行の内容が読み込み時から変わっています"
      confirmLabel="自分の入力で上書きする"
      cancelLabel="自分の入力を破棄する"
      destructive
      busy={busy}
      onConfirm={() => {
        if (current?.version !== undefined) onOverwrite(current.version);
      }}
      onCancel={onDiscard}
    >
      <p className="text-sm">
        保存しようとした内容は、この行を読み込んだ時点より新しい内容に変わっています
        （別タブでの操作や、他の利用者による変更が考えられます）。
        現在の値を確認してから選んでください。
      </p>
      <table className="mt-3 w-full text-xs">
        <thead className="text-left text-slate-500 dark:text-slate-400">
          <tr>
            <th className="py-1">項目</th>
            <th className="py-1">現在の値（保存済み）</th>
            <th className="py-1">自分の入力</th>
          </tr>
        </thead>
        <tbody>
          {changedColumns.map((name) => (
            <tr key={name} className="border-t border-slate-100 dark:border-slate-800">
              <td className="py-1">{labelOf(name)}</td>
              <td className="py-1 text-amber-700 dark:text-amber-400">
                {displayValue(current?.[name])}
              </td>
              <td className="py-1">{displayValue(attempted[name])}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </ConfirmDialog>
  );
}

// -----------------------------------------------------------------------------
/**
 * チェックした直接参照の先で一緒に消えるテーブルも `cascade` に含める。
 * API は「何を消すか」をテーブル名で名指しさせる契約なので、画面が
 * 見せている子孫（downstream）の名前を送る。
 */
function expandCascade(items: ReferenceCount[], selected: string[]): string[] {
  const names = new Set(selected);
  for (const item of items) {
    if (!selected.includes(item.table)) continue;
    for (const table of Object.keys(item.downstream ?? {})) names.add(table);
  }
  return [...names];
}

interface DeleteRowDialogProps {
  open: boolean;
  datasetId: number;
  resource: string;
  spec: TableSpec;
  row: TableRow | null;
  onCancel: () => void;
  onConfirm: (cascade: string[]) => void;
  busy: boolean;
  error: unknown;
}

const MODE_LABELS: Record<string, string> = {
  cascade: "この行と一緒に削除されます",
  detach: "参照が外れます（行は残ります）",
  block: "削除するには明示的な指定が必要です",
};

/**
 * 削除確認（UI 設計 1-6 / API 設計 1-8）。
 *
 * **何が消えるかを件数で示し、消してよいテーブルを名指しさせる。**
 * `cascade=true` のような曖昧な指定を作らないのは、「よく分からないが
 * 消えてよい」を許さないためである（要件16）。
 */
export function DeleteRowDialog({
  open,
  datasetId,
  resource,
  spec,
  row,
  onCancel,
  onConfirm,
  busy,
  error,
}: DeleteRowDialogProps) {
  const references = useRowReferences(datasetId, resource, row?.pk ?? null);
  const [cascade, setCascade] = useState<string[]>([]);

  const blocking: ReferenceCount[] = (references.data?.references ?? []).filter(
    (item) => item.mode === "block" && item.count > 0,
  );
  const undeletable = blocking.filter((item) => !item.cascade_allowed);
  const unresolved = blocking.filter(
    (item) => item.cascade_allowed && !cascade.includes(item.table),
  );

  // GTFS ID を見出しに出す。参照の展開形になっている表（calendar）でも
  // 内部 pk ではなく service_id を出す
  const label = row ? rowLabel(row, spec) : "";

  const disabledReason = undeletable.length
    ? `${undeletable.map((item) => item.table).join(" / ")} から参照されているため削除できません。`
    : unresolved.length
      ? "削除してよいデータにチェックを入れてください。"
      : null;

  return (
    <ConfirmDialog
      open={open}
      title={`${spec.label}「${label}」を削除しますか`}
      confirmLabel="削除する"
      destructive
      busy={busy}
      disabledReason={disabledReason}
      onConfirm={() =>
        onConfirm(expandCascade(references.data?.references ?? [], cascade))
      }
      onCancel={onCancel}
    >
      {references.isPending && (
        <ListSkeleton rows={3} label="影響範囲を確認中…" />
      )}

      {references.data && (
        <>
          {references.data.total === 0 ? (
            <p className="text-sm">この行を参照しているデータはありません。</p>
          ) : (
            <>
              <p className="text-sm">この行は他のデータから参照されています。</p>
              <ul className="mt-2 space-y-1 text-sm">
                {references.data.references
                  .filter((item) => item.count > 0)
                  .map((item) => {
                    const downstream = Object.entries(item.downstream ?? {}).filter(
                      ([, count]) => count > 0,
                    );
                    return (
                    <li
                      key={`${item.table}.${item.column}`}
                      className="flex flex-wrap items-center gap-2"
                    >
                      {item.mode === "block" && item.cascade_allowed ? (
                        <label className="flex items-center gap-2">
                          <input
                            type="checkbox"
                            checked={cascade.includes(item.table)}
                            onChange={(event) =>
                              setCascade((previous) =>
                                event.target.checked
                                  ? [...previous, item.table]
                                  : previous.filter((name) => name !== item.table),
                              )
                            }
                          />
                          <span>
                            {item.table}{" "}
                            <span className="tabular-nums">{item.count.toLocaleString()}</span>{" "}
                            件も削除する
                          </span>
                        </label>
                      ) : (
                        <span
                          className={
                            item.cascade_allowed
                              ? "text-slate-600 dark:text-slate-400"
                              : "text-rose-700 dark:text-rose-400"
                          }
                        >
                          {item.table}{" "}
                          <span className="tabular-nums">{item.count.toLocaleString()}</span> 件 —{" "}
                          {item.cascade_allowed
                            ? (MODE_LABELS[item.mode] ?? item.mode)
                            : "この単位では削除できません"}
                        </span>
                      )}
                      {downstream.length > 0 && (
                        <span className="text-xs text-slate-500 dark:text-slate-400">
                          さらに{" "}
                          {downstream
                            .map(
                              ([name, count]) =>
                                `${name} ${count.toLocaleString()} 件`,
                            )
                            .join("、")}
                          も削除されます
                        </span>
                      )}
                    </li>
                    );
                  })}
              </ul>
            </>
          )}

          {undeletable.length > 0 && (
            <p className="mt-2 rounded border border-rose-200 bg-rose-50 px-2 py-1 text-xs text-rose-800 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200">
              {undeletable.map((item) => item.table).join(" / ")}{" "}
              は、この行だけを消すとデータの意味が壊れるため連鎖削除できません。
              先に該当する便などを削除するか、この行を残してください。
            </p>
          )}
        </>
      )}

      {error !== null && error !== undefined && (
        <p className="mt-2 rounded border border-rose-200 bg-rose-50 px-2 py-1 text-xs text-rose-800 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200">
          {ApiError.is(error) ? describeError(error).message : "削除できませんでした。"}
        </p>
      )}
    </ConfirmDialog>
  );
}
