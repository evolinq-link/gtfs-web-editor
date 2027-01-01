import { useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useFloatingDropdownStyle } from "../../lib/useFloatingDropdownStyle";

import type { ColumnSpec, FilterOp, TableSpec } from "../../api/types";
import { enumOptionLabel } from "../../lib/enumOption";
import { useImeGuard } from "../../lib/imeEnter";
import { ReferencePicker } from "./ReferencePicker";
import type { FilterEntry } from "./useTableData";

/**
 * 表の操作部（列選択・フィルタ・ページング）。
 *
 * **演算子の候補は spec の `filter_ops` から作る**（API 設計 6-10）。
 * UI が提示する操作と API が受け付ける操作が定義上ずれないようにするため、
 * ここに演算子の一覧を書かない。
 */

const OP_LABELS: Record<FilterOp, string> = {
  eq: "＝",
  ne: "≠",
  lt: "＜",
  lte: "≦",
  gt: "＞",
  gte: "≧",
  contains: "含む",
  starts: "で始まる",
  ends: "で終わる",
  in: "いずれか",
  between: "範囲",
  isnull: "空である",
};

// -----------------------------------------------------------------------------
interface ColumnPickerProps {
  spec: TableSpec;
  visible: string[];
  onChange: (columns: string[]) => void;
}

export function ColumnPicker({ spec, visible, onChange }: ColumnPickerProps) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const dropdownStyle = useFloatingDropdownStyle(trigger, open, 280);

  const toggle = (name: string) => {
    // 列順は spec の順を保つ。選んだ順に並べると表の並びが安定しない
    const next = spec.columns
      .map((column) => column.name)
      .filter((candidate) =>
        candidate === name ? !visible.includes(name) : visible.includes(candidate),
      );
    onChange(next);
  };

  return (
    <div className="relative" onKeyDown={(event) => {
      if (event.key !== "Escape" || !open) return;
      event.stopPropagation();
      setOpen(false);
      trigger.current?.focus();
    }}>
      <button
        ref={trigger}
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        className="rounded border border-slate-300 px-2 py-1 text-sm hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
      >
        列 ({visible.length}/{spec.columns.length}) ▾
      </button>

      {open && dropdownStyle && createPortal(
        <div style={dropdownStyle} className="z-50 overflow-y-auto rounded-md border border-slate-200 bg-white p-3 shadow-lg dark:border-slate-700 dark:bg-slate-900">
          <div className="mb-2 flex gap-2 text-xs">
            <button
              type="button"
              className="rounded border border-slate-300 px-1.5 py-0.5 dark:border-slate-700"
              onClick={() => onChange(spec.columns.map((column) => column.name))}
            >
              全選択
            </button>
            <button
              type="button"
              className="rounded border border-slate-300 px-1.5 py-0.5 dark:border-slate-700"
              onClick={() =>
                onChange(
                  spec.columns
                    .filter((column) => column.requirement === "必須")
                    .map((column) => column.name),
                )
              }
            >
              必須列のみ
            </button>
          </div>
          {spec.columns.map((column) => (
            <label
              key={column.name}
              className="flex items-center gap-2 px-1 py-0.5 text-sm hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              <input
                type="checkbox"
                checked={visible.includes(column.name)}
                onChange={() => toggle(column.name)}
              />
              <span className="truncate">{column.label}</span>
              <span className="ml-auto truncate text-xs text-slate-600 dark:text-slate-300">{column.name}</span>
            </label>
          ))}
          {/* **列を絞ると入力も減る。** 新規作成・編集の入力欄はここで表示中の
              列だけになるため、めったに使わない列を外すと1行あたりの入力が
              楽になる（気付きにくいので明示する） */}
          <p className="mt-2 border-t border-slate-200 pt-2 text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
            ここで外した任意列は、次の編集から非表示になります。必須列と編集中の列は編集時に表示します。
          </p>
        </div>, document.body,
      )}
    </div>
  );
}

// -----------------------------------------------------------------------------
interface FilterBarProps {
  spec: TableSpec;
  filters: FilterEntry[];
  onChange: (filters: FilterEntry[]) => void;
  /** 参照先を検索するために必要（便や停留所を選ばせる）。 */
  datasetId: number;
  profile?: string | undefined;
}

export function FilterBar({ spec, filters, onChange, datasetId, profile }: FilterBarProps) {
  const filterable = spec.columns.filter((column) => column.filterable);
  const [draft, setDraft] = useState<FilterEntry>({ column: "", op: "eq", value: "" });
  const ime = useImeGuard();

  const columnSpec: ColumnSpec | undefined = filterable.find(
    (column) => column.name === draft.column,
  );
  const ops = columnSpec?.filter_ops ?? [];

  const add = () => {
    if (!draft.column) return;
    onChange([...filters, draft]);
    setDraft({ column: "", op: "eq", value: "" });
  };

  return (
    <div className="flex flex-wrap items-center gap-2">
      {filters.map((filter, index) => {
        const target = spec.columns.find((column) => column.name === filter.column);
        return (
          <span
            key={`${filter.column}-${filter.op}-${index}`}
            className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 text-xs dark:bg-slate-800"
          >
            <span>{target?.label ?? filter.column}</span>
            <span className="text-slate-500">{OP_LABELS[filter.op as FilterOp] ?? filter.op}</span>
            {filter.op !== "isnull" && <span className="font-medium">{filter.value}</span>}
            <button
              type="button"
              aria-label="このフィルタを外す"
              className="ml-1 text-slate-500 hover:text-slate-900 dark:hover:text-slate-100"
              onClick={() => onChange(filters.filter((_, position) => position !== index))}
            >
              ✕
            </button>
          </span>
        );
      })}

      <span className="inline-flex items-center gap-1">
        <select
          value={draft.column}
          onChange={(event) => {
            const name = event.target.value;
            const next = filterable.find((column) => column.name === name);
            setDraft({
              column: name,
              op: next?.filter_ops[0] ?? "eq",
              value: "",
            });
          }}
          className="rounded border border-slate-300 bg-white px-1 py-0.5 text-xs dark:border-slate-700 dark:bg-slate-900"
        >
          <option value="">＋ 絞り込み</option>
          {filterable.map((column) => (
            <option key={column.name} value={column.name}>
              {column.label}
            </option>
          ))}
        </select>

        {draft.column && (
          <>
            <select
              value={draft.op}
              onChange={(event) => setDraft({ ...draft, op: event.target.value })}
              className="rounded border border-slate-300 bg-white px-1 py-0.5 text-xs dark:border-slate-700 dark:bg-slate-900"
            >
              {ops.map((op) => (
                <option key={op} value={op}>
                  {OP_LABELS[op]}
                </option>
              ))}
            </select>

            {draft.op !== "isnull" &&
              // **参照列は選ばせる。** ID を暗記して打たせない（UI 設計 6-1）。
              // 完全一致以外（含む・で始まる）は文字列の部分一致なので入力欄のまま
              (columnSpec?.reference_table && (draft.op === "eq" || draft.op === "ne") ? (
                <ReferencePicker
                  datasetId={datasetId}
                  table={columnSpec.reference_table}
                  profile={profile}
                  value={draft.value}
                  onChange={(value) => setDraft({ ...draft, value })}
                  onCommit={(value) => {
                    // **選んだ時点で確定させる。**「追加」を押させない
                    if (draft.column) {
                      onChange([...filters, { ...draft, value }]);
                      setDraft({ column: "", op: "eq", value: "" });
                    }
                  }}
                />
              ) : columnSpec && columnSpec.enum_values.length > 0 ? (
                <select
                  value={draft.value}
                  onChange={(event) => setDraft({ ...draft, value: event.target.value })}
                  className="rounded border border-slate-300 bg-white px-1 py-0.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                >
                  <option value="">選択…</option>
                  {columnSpec.enum_values.map((item) => (
                    <option key={String(item.value)} value={String(item.value)}>
                      {enumOptionLabel(item)}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  value={draft.value}
                  onChange={(event) => setDraft({ ...draft, value: event.target.value })}
                  onCompositionEnd={ime.onCompositionEnd}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && ime.isCommitKey(event)) add();
                  }}
                  placeholder={draft.op === "between" ? "下限,上限" : "値"}
                  className="w-32 rounded border border-slate-300 px-1 py-0.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                />
              ))}

            <button
              type="button"
              onClick={add}
              className="rounded bg-slate-900 px-2 py-0.5 text-xs text-white dark:bg-slate-100 dark:text-slate-900"
            >
              追加
            </button>
          </>
        )}
      </span>
    </div>
  );
}

// -----------------------------------------------------------------------------
/** 現在の絞り込みから、指定した列の `eq` 演算子の値を取り出す（無ければ空欄）。 */
function eqValueOf(filters: FilterEntry[], column: string): string {
  return filters.find((filter) => filter.column === column && filter.op === "eq")?.value ?? "";
}

/**
 * 指定した列の `eq` 絞り込みを差し替える。**列単位で 1 件に保つ。**
 * 空文字なら外す（クイックフィルタは「選ぶ／未選択に戻す」の操作なので、
 * 空欄イコール絞り込み無しにする）。
 */
function withEqFilter(filters: FilterEntry[], column: string, value: string): FilterEntry[] {
  const rest = filters.filter((filter) => !(filter.column === column && filter.op === "eq"));
  return value === "" ? rest : [...rest, { column, op: "eq", value }];
}

interface TripQuickFiltersProps {
  spec: TableSpec;
  filters: FilterEntry[];
  onChange: (filters: FilterEntry[]) => void;
  datasetId: number;
  profile?: string | undefined;
}

/**
 * 便（`trips`）の一覧を、列を選ばずに絞り込む（要件18）。
 *
 * **ルート・運行日・方向は便を探すときに毎回使う。** 「＋ 絞り込み」で列を
 * 選ぶ手間を挟まず、常に出しておく。`FilterBar` と同じ `filters` state を
 * 読み書きするので、ここで選んだ内容は下のチップにも現れ、チップを外せば
 * こちらも空欄に戻る（二重に状態を持たない）。
 */
export function TripQuickFilters({
  spec,
  filters,
  onChange,
  datasetId,
  profile,
}: TripQuickFiltersProps) {
  const routeColumn = spec.columns.find((column) => column.name === "route_id");
  const serviceColumn = spec.columns.find((column) => column.name === "service_id");
  const directionColumn = spec.columns.find((column) => column.name === "direction_id");

  return (
    <>
      {routeColumn?.reference_table && (
        <label className="flex items-center gap-1 text-xs text-slate-600 dark:text-slate-300">
          路線
          <ReferencePicker
            datasetId={datasetId}
            table={routeColumn.reference_table}
            profile={profile}
            value={eqValueOf(filters, "route_id")}
            onChange={() => {}}
            onCommit={(value) => onChange(withEqFilter(filters, "route_id", value))}
          />
        </label>
      )}
      {serviceColumn?.reference_table && (
        <label className="flex items-center gap-1 text-xs text-slate-600 dark:text-slate-300">
          運行日
          <ReferencePicker
            datasetId={datasetId}
            table={serviceColumn.reference_table}
            profile={profile}
            value={eqValueOf(filters, "service_id")}
            onChange={() => {}}
            onCommit={(value) => onChange(withEqFilter(filters, "service_id", value))}
          />
        </label>
      )}
      {directionColumn && directionColumn.enum_values.length > 0 && (
        <label className="flex items-center gap-1 text-xs text-slate-600 dark:text-slate-300">
          方向
          <select
            value={eqValueOf(filters, "direction_id")}
            onChange={(event) => onChange(withEqFilter(filters, "direction_id", event.target.value))}
            className="rounded border border-slate-300 bg-white px-1 py-0.5 text-xs dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">すべて</option>
            {directionColumn.enum_values.map((item) => (
              <option key={String(item.value)} value={String(item.value)}>
                {enumOptionLabel(item)}
              </option>
            ))}
          </select>
        </label>
      )}
    </>
  );
}

// -----------------------------------------------------------------------------
interface PaginationProps {
  page: number;
  pageSize: number;
  total: number | null;
  hasMore: boolean;
  rowCount: number;
  /** 初回取得中。件数がまだ決まっていないことを「0 件」と区別する。 */
  loading?: boolean;
  /** キーセットページング（巨大テーブル）では番号を出さない。 */
  keyset: boolean;
  onPageChange: (page: number) => void;
  onNext: () => void;
  onPrevious: () => void;
  canGoBack: boolean;
}

export function Pagination({
  page,
  pageSize,
  total,
  hasMore,
  rowCount,
  loading = false,
  keyset,
  onPageChange,
  onNext,
  onPrevious,
  canGoBack,
}: PaginationProps) {
  const first = (page - 1) * pageSize + 1;
  const last = first + rowCount - 1;

  // **`total === null` のときページ番号ジャンプを出さない**（API 設計 1-6）。
  // 絞り込み後の件数を数えられない大規模テーブルではこの状態になる。
  const showNumbers = !keyset && total !== null;
  const lastPage = total !== null ? Math.max(1, Math.ceil(total / pageSize)) : 1;

  const numbers: number[] = [];
  if (showNumbers) {
    const start = Math.max(1, page - 2);
    const end = Math.min(lastPage, start + 4);
    for (let index = start; index <= end; index += 1) numbers.push(index);
  }

  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span className="text-slate-600 dark:text-slate-400" role={loading ? "status" : undefined}>
        {loading
          ? "件数を読み込み中…"
          : rowCount === 0
            ? "0 件"
            : keyset
              ? `${rowCount} 件表示${total !== null ? `（全 ${total.toLocaleString()} 行）` : ""}`
              : `${first.toLocaleString()}–${last.toLocaleString()} / ${
                  total !== null ? `${total.toLocaleString()} 件` : "件数不明"
                }`}
      </span>

      <div className="ml-auto flex items-center gap-1">
        <button
          type="button"
          onClick={onPrevious}
          disabled={loading || !canGoBack}
          className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40 dark:border-slate-700"
        >
          ‹
        </button>

        {showNumbers &&
          numbers.map((number) => (
            <button
              key={number}
              type="button"
              onClick={() => onPageChange(number)}
              className={`rounded px-2 py-0.5 ${
                number === page
                  ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                  : "border border-slate-300 dark:border-slate-700"
              }`}
            >
              {number}
            </button>
          ))}

        <button
          type="button"
          onClick={onNext}
          disabled={loading || !hasMore}
          className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40 dark:border-slate-700"
        >
          ›
        </button>
      </div>
    </div>
  );
}
