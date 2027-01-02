import { useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useFloatingDropdownStyle } from "../../lib/useFloatingDropdownStyle";

import type { ColumnSpec, FilterOp, TableSpec } from "../../api/types";
import { Icon } from "../../components/Icon";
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
        className="inline-flex items-center gap-1 rounded border border-[var(--ui-border)] px-2 py-1 text-sm hover:bg-[var(--ui-surface-subtle)]"
      >
        <Icon name="columns" size={14} />
        列 ({visible.length}/{spec.columns.length})
        <Icon name="chevronDown" size={12} />
      </button>

      {open && dropdownStyle && createPortal(
        <div style={dropdownStyle} className="z-50 overflow-y-auto rounded-[var(--radius-card)] border border-[var(--ui-border)] bg-[var(--ui-surface)] p-3 shadow-[var(--ui-shadow-overlay)]">
          {/* **列を絞ると入力も減る。** 注記はスクロールしても上部に固定する */}
          <p className="sticky -top-3 z-10 -mx-3 -mt-3 mb-2 border-b border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-text-muted)]">
            ここで外した任意列は、次の編集から非表示になります。必須列と編集中の列は編集時に表示します。
          </p>
          <div className="mb-2 flex gap-2 text-xs">
            <button
              type="button"
              className="rounded border border-[var(--ui-border)] px-1.5 py-0.5 hover:bg-[var(--ui-surface-subtle)]"
              onClick={() => onChange(spec.columns.map((column) => column.name))}
            >
              全選択
            </button>
            <button
              type="button"
              className="rounded border border-[var(--ui-border)] px-1.5 py-0.5 hover:bg-[var(--ui-surface-subtle)]"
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
              className="flex items-center gap-2 px-1 py-0.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
            >
              <input
                type="checkbox"
                checked={visible.includes(column.name)}
                onChange={() => toggle(column.name)}
              />
              <span className="truncate">{column.label}</span>
              <span className="ml-auto truncate font-mono text-xs text-[var(--ui-text-muted)]">{column.name}</span>
            </label>
          ))}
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
            className="inline-flex items-center gap-1 rounded bg-[var(--state-neutral-bg)] px-2 py-0.5 text-xs"
          >
            <span>{target?.label ?? filter.column}</span>
            <span className="text-[var(--ui-text-muted)]">{OP_LABELS[filter.op as FilterOp] ?? filter.op}</span>
            {filter.op !== "isnull" && <span className="font-medium">{filter.value}</span>}
            <button
              type="button"
              aria-label="このフィルタを外す"
              className="ml-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
              onClick={() => onChange(filters.filter((_, position) => position !== index))}
            >
              <Icon name="close" size={12} />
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
          className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-0.5 text-xs bg-[var(--ui-surface)]"
        >
          <option value="">絞り込みを追加</option>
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
              className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-0.5 text-xs bg-[var(--ui-surface)]"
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
                  className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-0.5 text-xs bg-[var(--ui-surface)]"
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
                  className="w-32 rounded border border-[var(--ui-border)] px-1 py-0.5 text-xs bg-[var(--ui-surface)]"
                />
              ))}

            <button
              type="button"
              onClick={add}
              className="rounded bg-[var(--ui-accent)] px-2 py-0.5 text-xs text-white hover:bg-[var(--ui-accent-hover)]"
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
        <label className="flex items-center gap-1 text-xs text-[var(--ui-text-muted)]">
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
        <label className="flex items-center gap-1 text-xs text-[var(--ui-text-muted)]">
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
        <label className="flex items-center gap-1 text-xs text-[var(--ui-text-muted)]">
          方向
          <select
            value={eqValueOf(filters, "direction_id")}
            onChange={(event) => onChange(withEqFilter(filters, "direction_id", event.target.value))}
            className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-0.5 text-xs bg-[var(--ui-surface)]"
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
      <span className="text-[var(--ui-text-muted)]" role={loading ? "status" : undefined}>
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
          aria-label="前のページ"
          className="rounded border border-[var(--ui-border)] px-1.5 py-1"
        >
          <Icon name="chevronLeft" size={14} />
        </button>

        {showNumbers &&
          numbers.map((number) => (
            <button
              key={number}
              type="button"
              onClick={() => onPageChange(number)}
              className={`min-w-7 rounded px-2 py-0.5 tabular-nums ${
                number === page
                  ? "border border-[var(--ui-accent)] bg-[var(--ui-accent-soft)] font-semibold text-[var(--ui-accent)]"
                  : "border border-[var(--ui-border)] hover:bg-[var(--ui-surface-subtle)]"
              }`}
            >
              {number}
            </button>
          ))}

        <button
          type="button"
          onClick={onNext}
          disabled={loading || !hasMore}
          aria-label="次のページ"
          className="rounded border border-[var(--ui-border)] px-1.5 py-1"
        >
          <Icon name="chevronRight" size={14} />
        </button>
      </div>
    </div>
  );
}
