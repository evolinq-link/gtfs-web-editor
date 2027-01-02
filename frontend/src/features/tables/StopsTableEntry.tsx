import { Fragment, Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ClipboardEvent, KeyboardEvent } from "react";
import { Link } from "react-router-dom";

import { ApiError, api } from "../../api/client";
import type { TableRow } from "../../api/types";
import { Icon } from "../../components/Icon";
import { describeError } from "../../lib/errors";
import { useImeGuard } from "../../lib/imeEnter";
import { useToast } from "../../components/toastContext";
import {
  STOPS_TABLE_COLUMNS,
  activeStopsRows,
  buildStopsRequestRows,
  emptyStopsRow,
  existingStopsRow,
  isRowEmpty,
  parseClipboardTable,
  pasteIntoStopsRows,
  previewValueText,
  stopsRowLatLon,
} from "./stopsTableModel";
export type { StopsTableRow } from "./stopsTableModel";
import type { StopsTablePreviewItem, StopsTableResult, StopsTableRow } from "./stopsTableModel";

// Leaflet は重いので、開くまで読み込まない
const LocationPickerDialog = lazy(() => import("./LocationPickerDialog"));

const INITIAL_ROWS = 5;

interface StopsTableEntryProps {
  datasetId: number;
  editable: boolean;
  disabledReason: string | null;
  visibleStops: TableRow[];
  /** 検索・絞り込みで 0 件になったときは空入力行を出さない。 */
  allowBlankRows?: boolean;
  /** 表示する列。省略時は全列（テスト・単独利用向け）。 */
  visibleColumns?: string[];
  /** 検索・絞り込みで 0 件になったときの案内。 */
  emptyMessage?: string;
  onClearSearch?: (() => void) | undefined;
  selected: Set<number>;
  onToggleSelect: (pk: number) => void;
  onToggleAll: (pks: number[]) => void;
  onRequestDelete: (row: TableRow) => void;
  onDraftChange: (dirty: boolean) => void;
  onApplyingChange: (applying: boolean) => void;
  onApplied: () => void;
}

function actionLabel(action: StopsTablePreviewItem["action"]): string | null {
  if (action === "create") return "新規";
  if (action === "update") return "更新";
  if (action === "error") return "エラー";
  return null;
}

/**
 * 停留所を表形式で直接編集する。
 *
 * 一覧に表示している停留所をこの表へ読み込み、セルを直接入力して
 * まとめて反映する。Excel のダウンロード・アップロードを挟まず、
 * セルのコピー＆貼り付け（タブ区切り）にも対応する。
 * 新規行は「+ 停留所を追加」で表の末尾に足せる。
 */
export function StopsTableEntry({
  datasetId,
  editable,
  disabledReason,
  visibleStops,
  allowBlankRows = true,
  visibleColumns,
  emptyMessage,
  onClearSearch,
  selected,
  onToggleSelect,
  onToggleAll,
  onRequestDelete,
  onDraftChange,
  onApplyingChange,
  onApplied,
}: StopsTableEntryProps) {
  const toast = useToast();
  const ime = useImeGuard();
  const nextKeyRef = useRef(0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const displayColumns = useMemo(
    () =>
      visibleColumns
        ? STOPS_TABLE_COLUMNS.filter((column) => visibleColumns.includes(column.name))
        : STOPS_TABLE_COLUMNS,
    [visibleColumns],
  );
  const newRow = useCallback(() => emptyStopsRow(nextKeyRef.current++), []);
  const rowsFromVisible = useCallback(
    (stops: TableRow[], allowBlanks = true) => {
      const loaded = stops.flatMap((row) =>
        typeof row.version === "number"
          ? [existingStopsRow(nextKeyRef.current++, { ...row, version: row.version })]
          : [],
      );
      return loaded.length > 0
        ? loaded
        : allowBlanks
          ? Array.from({ length: INITIAL_ROWS }, () => newRow())
          : [];
    },
    [newRow],
  );
  const [rows, setRows] = useState<StopsTableRow[]>(() =>
    rowsFromVisible(visibleStops, allowBlankRows),
  );
  const [preview, setPreview] = useState<{ signature: string; result: StopsTableResult } | null>(
    null,
  );
  const [previewing, setPreviewing] = useState(false);
  const [previewError, setPreviewError] = useState<unknown>(null);
  const [applying, setApplying] = useState(false);
  const [savingRowKey, setSavingRowKey] = useState<number | null>(null);
  const [lastResult, setLastResult] = useState<StopsTableResult | null>(null);
  const [pasteError, setPasteError] = useState<string | null>(null);
  const [enterErrors, setEnterErrors] = useState<Record<number, string[]>>({});
  const [focusTarget, setFocusTarget] = useState<{ key: number; column: string } | null>(null);

  /** 位置を地図から選んでいる行（表の key）。 */
  const [pickingKey, setPickingKey] = useState<number | null>(null);

  const active = useMemo(() => activeStopsRows(rows), [rows]);
  const signature = useMemo(
    () => JSON.stringify(buildStopsRequestRows(active)),
    [active],
  );
  const visibleSignature = useMemo(
    () =>
      JSON.stringify(
        visibleStops.map((row) => [
          row.pk,
          row.version,
          ...STOPS_TABLE_COLUMNS.map(({ name }) => previewValueText(row[name])),
        ]),
      ),
    [visibleStops],
  );
  const effectiveSignature = `${allowBlankRows ? "blanks" : "empty"}:${visibleSignature}`;
  const loadedVisibleSignature = useRef(effectiveSignature);
  const busy = applying || savingRowKey !== null;

  const dirty = active.length > 0;
  useEffect(() => onDraftChange(dirty), [dirty, onDraftChange]);
  useEffect(() => () => onDraftChange(false), [onDraftChange]);
  useEffect(() => onApplyingChange(busy), [busy, onApplyingChange]);
  useEffect(() => () => onApplyingChange(false), [onApplyingChange]);

  // 検索・削除・反映後の再取得で表示中の停留所が変わったら、未編集のときだけ
  // 表へ読み込み直す。未保存の入力を外部の更新で黙って捨てない。
  useEffect(() => {
    if (effectiveSignature === loadedVisibleSignature.current) return;
    if (dirty) return;
    loadedVisibleSignature.current = effectiveSignature;
    const blanks = rows.filter((row) => !row.original && isRowEmpty(row));
    const loaded = visibleStops.flatMap((row) =>
      typeof row.version === "number"
        ? [existingStopsRow(nextKeyRef.current++, { ...row, version: row.version })]
        : [],
    );
    setRows(
      loaded.length > 0
        ? [...loaded, ...blanks]
        : allowBlankRows
          ? blanks.length > 0
            ? blanks
            : rowsFromVisible([], true)
          : [],
    );
    setPasteError(null);
    setLastResult(null);
  }, [
    allowBlankRows,
    dirty,
    effectiveSignature,
    rows,
    rowsFromVisible,
    visibleStops,
  ]);

  useEffect(() => {
    if (focusTarget === null || busy) return;
    const container = scrollRef.current;
    if (!container) return;
    const cell = container.querySelector<HTMLElement>(
      `td[data-stop-row="${focusTarget.key}"][data-stop-column="${focusTarget.column}"]`,
    );
    const control = cell?.querySelector<HTMLElement>("input, select");
    if (!control) return;
    control.focus();
    cell?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    setFocusTarget(null);
  }, [busy, focusTarget, rows]);

  useEffect(() => {
    if (!editable || active.length === 0) {
      setPreview(null);
      setPreviewing(false);
      setPreviewError(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      if (cancelled) return;
      setPreviewing(true);
      api
        .post<StopsTableResult>(`/api/datasets/${datasetId}/stops/table/preview`, {
          rows: buildStopsRequestRows(active),
        })
        .then((result) => {
          if (cancelled) return;
          setPreview({ signature, result });
          setPreviewError(null);
        })
        .catch((error: unknown) => {
          if (cancelled) return;
          setPreview(null);
          setPreviewError(error);
        })
        .finally(() => {
          if (!cancelled) setPreviewing(false);
        });
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [editable, datasetId, active, signature]);

  const currentPreview = preview !== null && preview.signature === signature ? preview.result : null;
  const previewByKey = useMemo(() => {
    const map = new Map<number, StopsTablePreviewItem>();
    if (currentPreview === null) return map;
    active.forEach((row, index) => {
      const item = currentPreview.items[index];
      if (item) map.set(row.key, item);
    });
    return map;
  }, [active, currentPreview]);

  const canApply =
    editable &&
    !busy &&
    !previewing &&
    currentPreview !== null &&
    currentPreview.items.some(
      (item) =>
        item.errors.length === 0 && (item.action === "create" || item.action === "update"),
    );

  const pickingRow =
    pickingKey === null ? undefined : rows.find((row) => row.key === pickingKey);
  /** 座標が未入力の行は、自動設定される位置（無ければ親の位置）から始める。 */
  const pickingCenter = () => {
    if (!pickingRow) return null;
    const automatic = previewByKey.get(pickingRow.key)?.values;
    const parentId = (pickingRow.values.parent_station ?? "").trim();
    const parent =
      parentId === ""
        ? undefined
        : rows.find((row) => (row.values.stop_id ?? "").trim() === parentId);
    return (
      (automatic ? stopsRowLatLon(automatic) : null) ??
      (parent ? stopsRowLatLon(parent.values) : null)
    );
  };
  const closePicker = () => {
    if (pickingKey !== null) setFocusTarget({ key: pickingKey, column: "stop_lat" });
    setPickingKey(null);
  };

  const setCell = (key: number, column: string, value: string) => {
    setRows((previous) =>
      previous.map((row) =>
        row.key === key ? { ...row, values: { ...row.values, [column]: value } } : row,
      ),
    );
    setEnterErrors((previous) => {
      if (!(key in previous)) return previous;
      const next = { ...previous };
      delete next[key];
      return next;
    });
  };

  const scrollToBottom = () => {
    window.setTimeout(() => {
      const area = scrollRef.current;
      if (area) area.scrollTop = area.scrollHeight;
    }, 0);
  };

  const addRow = () => {
    setRows((previous) => [...previous, newRow()]);
    scrollToBottom();
  };

  const copyRow = (row: StopsTableRow) => {
    const values = Object.fromEntries(
      STOPS_TABLE_COLUMNS.map(({ name }) => [name, row.values[name] ?? ""]),
    );
    values.stop_id = "";
    values.stop_code = "";
    setRows((previous) => [...previous, { key: nextKeyRef.current++, values }]);
    scrollToBottom();
  };

  const resetToVisible = () => {
    if (dirty && !window.confirm("未保存の入力を破棄しますか？")) return;
    loadedVisibleSignature.current = visibleSignature;
    setRows(rowsFromVisible(visibleStops));
    setLastResult(null);
    setPasteError(null);
    setEnterErrors({});
    setFocusTarget(null);
  };

  const removeRow = (key: number) => {
    setRows((previous) => {
      const next = previous.filter((row) => row.key !== key);
      return next.length > 0 ? next : [newRow()];
    });
  };

  const handlePaste = (event: ClipboardEvent<HTMLTableElement>) => {
    if (!editable || busy || !(event.target instanceof HTMLElement)) return;
    const cell = event.target.closest<HTMLElement>("td[data-stop-column]");
    if (!cell) return;
    const text = event.clipboardData.getData("text/plain");
    if (!/[\t\r\n]/.test(text)) return;
    event.preventDefault();
    const matrix = parseClipboardTable(text);
    if (matrix.length === 0) return;
    const startRowIndex = rows.findIndex((row) => String(row.key) === cell.dataset.stopRow);
    const startColumnIndex = STOPS_TABLE_COLUMNS.findIndex(
      ({ name }) => name === cell.dataset.stopColumn,
    );
    if (startRowIndex < 0 || startColumnIndex < 0) return;
    const headers = matrix[0]?.map((value) => value.trim()) ?? [];
    const mapped = headers.map((name) => STOPS_TABLE_COLUMNS.findIndex((column) => column.name === name));
    const hasHeaders = mapped.length > 1 && mapped.every((index) => index >= 0);
    const targetColumns = hasHeaders ? mapped : undefined;
    if (hasHeaders) matrix.shift();
    if (!matrix.length) return;
    if (targetColumns && (new Set(targetColumns).size !== targetColumns.length ||
        matrix.some((line) => line.length > targetColumns.length))) {
      setPasteError("Excelの列見出しに重複があるか、データ列の数が見出しを超えています。");
      return;
    }
    if (startRowIndex + matrix.length > 3000 ||
        (!targetColumns && matrix.some((line) => startColumnIndex + line.length > STOPS_TABLE_COLUMNS.length))) {
      setPasteError("貼り付け範囲が表の幅または3,000行の上限を超えています。");
      return;
    }
    const idIndex = STOPS_TABLE_COLUMNS.findIndex(({ name }) => name === "stop_id");
    const idOffset = targetColumns?.indexOf(idIndex) ?? idIndex - startColumnIndex;
    if (idOffset >= 0 && matrix.some((line, index) => {
      const original = rows[startRowIndex + index]?.original;
      const pastedId = line[idOffset]?.trim();
      return original && pastedId && pastedId !== original.values.stop_id;
    })) {
      setPasteError("貼り付け範囲の stop_id が既存行と一致しません。範囲を確認してください。");
      return;
    }
    setPasteError(null);
    setRows(pasteIntoStopsRows(
      rows, startRowIndex, startColumnIndex, matrix, () => nextKeyRef.current++, targetColumns,
    ).rows);
  };

  const applyRows = async () => {
    if (!canApply || busy) return;
    const submitted = activeStopsRows(rows);
    setApplying(true);
    setLastResult(null);
    setEnterErrors({});
    try {
      const result = await api.post<StopsTableResult>(
        `/api/datasets/${datasetId}/stops/table/apply`,
        { rows: buildStopsRequestRows(submitted) },
      );
      setLastResult(result);
      const results = new Map(submitted.map((row, index) => [row.key, result.items[index]]));
      const hasExistingRows = rows.some((row) => row.original);
      const remaining = (hasExistingRows ? rows : submitted).flatMap((row) => {
        const item = results.get(row.key);
        if (!item || item.action === "error" || item.action === null) return [row];
        const values = Object.fromEntries(
          STOPS_TABLE_COLUMNS.map(({ name }) => [name, previewValueText(item.values[name])]),
        );
        if (row.original && typeof item.version === "number") {
          return [{
            ...row,
            values,
            original: { ...row.original, version: item.version, values },
          }];
        }
        // 新規行で参照の設定だけ失敗した場合は、発行済みIDを残して再試行する。
        if (item.errors.length) {
          return [{
            ...row,
            values: { ...values, ...Object.fromEntries(
              Object.entries(row.values).filter(([, value]) => value.trim() !== ""),
            ) },
          }];
        }
        return [];
      });
      setRows(remaining.length > 0 ? remaining : Array.from({ length: INITIAL_ROWS }, () => newRow()));
      setPreview(null);
      setPreviewError(null);
      if (result.created + result.updated > 0) {
        onApplied();
        toast.showSuccess(
          result.errors.length > 0 ? "一部の停留所を反映しました" : "停留所を反映しました",
          `作成 ${result.created} 件 / 更新 ${result.updated} 件${
            result.errors.length > 0 ? ` / エラー ${result.errors.length} 件` : ""
          }`,
        );
      }
    } catch (error) {
      toast.showError(error);
    } finally {
      setApplying(false);
    }
  };

  const previewErrors = currentPreview?.errors ?? [];
  const allSelected =
    visibleStops.length > 0 && visibleStops.every((row) => selected.has(row.pk));

  const confirmRowAndAddNext = async (rowKey: number, column: string) => {
    if (!editable || busy) return;
    const rowIndex = rows.findIndex((row) => row.key === rowKey);
    if (rowIndex < 0) return;
    const row = rows[rowIndex];
    if (!row) return;
    const hasInput = activeStopsRows([row]).length > 0;
    if (!hasInput) {
      const after = rows[rowIndex + 1];
      if (!row.original && isRowEmpty(row)) {
        if (after && !after.original && isRowEmpty(after)) {
          setFocusTarget({ key: after.key, column });
        }
        return;
      }
      if (after && !after.original && isRowEmpty(after)) {
        setFocusTarget({ key: after.key, column });
        return;
      }
      const blank = newRow();
      setRows([...rows.slice(0, rowIndex + 1), blank, ...rows.slice(rowIndex + 1)]);
      setFocusTarget({ key: blank.key, column });
      return;
    }
    const requestRows = buildStopsRequestRows([row]);
    if (requestRows.length === 0) return;
    setSavingRowKey(rowKey);
    setLastResult(null);
    setPasteError(null);
    setEnterErrors((previous) => {
      if (!(rowKey in previous)) return previous;
      const next = { ...previous };
      delete next[rowKey];
      return next;
    });
    try {
      const result = await api.post<StopsTableResult>(
        `/api/datasets/${datasetId}/stops/table/apply`,
        { rows: requestRows },
      );
      const item = result.items[0];
      if (!item || item.errors.length > 0 || (item.action !== "create" && item.action !== "update")) {
        setLastResult(result);
        setPreview(null);
        setEnterErrors((previous) => ({
          ...previous,
          [rowKey]: item?.errors.length ? item.errors : ["反映できませんでした。"],
        }));
        return;
      }
      const values = Object.fromEntries(
        STOPS_TABLE_COLUMNS.map(({ name }) => [name, previewValueText(item.values[name])]),
      );
      const savedPk = row.original?.pk ?? item.pk;
      const savedVersion = item.version ?? row.original?.version;
      const savedRow: StopsTableRow =
        typeof savedPk === "number" && typeof savedVersion === "number"
          ? { ...row, values, original: { pk: savedPk, version: savedVersion, values } }
          : { ...row, values };
      const after = rows[rowIndex + 1];
      let nextRows = rows.map((current, index) => (index === rowIndex ? savedRow : current));
      let nextKey: number;
      if (after && !after.original && isRowEmpty(after)) {
        nextKey = after.key;
      } else {
        const blank = newRow();
        nextKey = blank.key;
        nextRows = [
          ...nextRows.slice(0, rowIndex + 1),
          blank,
          ...nextRows.slice(rowIndex + 1),
        ];
      }
      setRows(nextRows);
      setPreview(null);
      setPreviewError(null);
      setFocusTarget({ key: nextKey, column });
      toast.showSuccess(
        item.action === "create" ? "行を確定して追加しました" : "行を確定しました",
        item.stop_id ? String(item.stop_id) : undefined,
      );
      onApplied();
    } catch (error) {
      toast.showError(error);
    } finally {
      setSavingRowKey(null);
    }
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTableElement>) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
    if (!ime.isCommitKey(event)) return;
    if (!(event.target instanceof HTMLElement)) return;
    if (event.target.tagName !== "INPUT" && event.target.tagName !== "SELECT") return;
    const cell = event.target.closest<HTMLElement>("td[data-stop-column]");
    if (!cell) return;
    event.preventDefault();
    const rowKey = Number(cell.dataset.stopRow);
    const column = cell.dataset.stopColumn;
    if (!Number.isFinite(rowKey) || !column) return;
    void confirmRowAndAddNext(rowKey, column);
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col text-xs">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-[var(--ui-border)] px-3 py-2">
        <span className="text-sm font-medium">停留所を表形式で直接編集</span>
        <span className="text-[var(--ui-text-muted)]">
          セルを直接入力できます。空欄にすると値を消去します。
        </span>
        <button
          type="button"
          onClick={addRow}
          disabled={!editable || busy || rows.length >= 3000}
          aria-label="+ 停留所を追加"
          className="inline-flex items-center gap-1 rounded border border-[var(--ui-border)] px-2 py-1 hover:bg-[var(--ui-surface-subtle)]"
        >
          <Icon name="plus" size={14} />
          停留所を追加
        </button>
        <button
          type="button"
          onClick={resetToVisible}
          disabled={!editable || busy}
          className="rounded border border-[var(--ui-border)] px-2 py-1 hover:bg-[var(--ui-surface-subtle)] disabled:opacity-50"
        >
          変更を破棄
        </button>
        <span className="text-[var(--ui-text-muted)]">
          Enter で行を確定して次の行へ、Excel のセル範囲は Ctrl+V で貼り付けできます。
        </span>
        {previewing && (
          <span role="status" className="ml-auto text-[var(--ui-accent)]">
            確認中…
          </span>
        )}
      </div>

      {!editable && disabledReason !== null && (
        <p className="shrink-0 px-3 py-1 text-[var(--state-warning-text)]">{disabledReason}</p>
      )}

      {(pasteError !== null || previewError !== null || (lastResult?.errors.length ?? 0) > 0) && (
        <div className="shrink-0 space-y-1 px-3 py-1">
          {pasteError !== null && (
            <p role="alert" className="text-[var(--state-error-text)]">{pasteError}</p>
          )}
          {previewError !== null && (
            <p className="rounded border border-[var(--state-warning-border)] bg-[var(--state-warning-bg)] px-2 py-1 text-[var(--state-warning-text)]">
              入力内容の確認に失敗しました:{" "}
              {ApiError.is(previewError)
                ? describeError(previewError).message
                : "通信エラーが発生しました。"}
              {ApiError.is(previewError) && previewError.requestId
                ? `（リクエストID ${previewError.requestId}）`
                : ""}
            </p>
          )}
          {lastResult !== null && lastResult.errors.length > 0 && (
            <p className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-2 py-1 text-[var(--state-error-text)]">
              前回の反映: 作成 {lastResult.created} 件 / 更新 {lastResult.updated} 件 / エラー{" "}
              {lastResult.errors.length} 件。エラーの行は表に残しています。
            </p>
          )}
        </div>
      )}

      {currentPreview !== null && (
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-[var(--state-info-border)] bg-[var(--state-info-bg)] px-3 py-1.5">
          <span>
            この内容で{" "}
            <strong>作成 {currentPreview.created} 件</strong> /{" "}
            <strong>更新 {currentPreview.updated} 件</strong>
            {previewErrors.length > 0 && (
              <>
                {" / "}
                <strong className="text-[var(--state-error-text)]">
                  エラー {previewErrors.length} 件
                </strong>
              </>
            )}
          </span>
          <span className="text-[var(--ui-text-muted)]">
            青い薄字は新規行の自動設定値です。入力すると上書きできます。
          </span>
          <button
            type="button"
            onClick={() => void applyRows()}
            disabled={!canApply}
            title={
              canApply
                ? "表示している内容で停留所を作成・更新します"
                : "反映できる行がありません"
            }
            className="ml-auto rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent-hover)] disabled:bg-[var(--ui-disabled-bg)] disabled:text-[var(--ui-disabled-text)]"
          >
            {applying || savingRowKey !== null
              ? "反映中…"
              : `この内容で反映（${currentPreview.created + currentPreview.updated} 件）`}
          </button>
        </div>
      )}

      <div
        ref={scrollRef}
        className="table-workspace-scroll relative max-h-[70vh] overflow-auto"
      >
        <table
          className="data-table stops-edit-table w-full border-collapse text-[13px]"
          onPaste={handlePaste}
          onKeyDown={handleKeyDown}
        >
          <thead className="sticky top-0 z-10">
            <tr>
              <th className="whitespace-nowrap border-b border-[var(--ui-border)] px-2 py-1.5 text-left font-medium">
                {visibleStops.length > 0 && (
                  <input
                    type="checkbox"
                    checked={allSelected}
                    disabled={busy}
                    onChange={() => onToggleAll(visibleStops.map((row) => row.pk))}
                    aria-label="表示中の行をすべて選択"
                    className="mr-1 align-middle"
                  />
                )}
                <span className="align-middle">行</span>
              </th>
              {displayColumns.map((column) => (
                <th
                  key={column.name}
                  scope="col"
                  className={`whitespace-nowrap text-left font-semibold ${
                    column.name === "stop_name" ? "primary-col" : ""
                  } ${column.name === "stop_lat" || column.name === "stop_lon" ? "text-right" : ""}`}
                >
                  {column.label}
                  {column.required && (
                    <span className="ml-0.5 text-[var(--state-error-text)]" aria-label="必須">
                      *
                    </span>
                  )}
                </th>
              ))}
              {/* 列が多く横に長い。操作（地図・複製・削除）は右端に固定して常に見せる */}
              <th className="action-col w-px text-right font-semibold">
                操作
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td
                  colSpan={displayColumns.length + 2}
                  className="px-3 py-10 text-center text-[var(--ui-text-muted)]"
                >
                  <p>{emptyMessage ?? "条件に一致する停留所がありません。"}</p>
                  {onClearSearch && (
                    <button
                      type="button"
                      onClick={onClearSearch}
                      className="mt-2 rounded border border-[var(--ui-border)] px-2.5 py-1 text-xs hover:bg-[var(--ui-surface-subtle)]"
                    >
                      検索を解除
                    </button>
                  )}
                </td>
              </tr>
            )}
            {rows.map((row, rowIndex) => {
              const item = previewByKey.get(row.key);
              const badge = actionLabel(item?.action ?? null);
              const rowErrors = [...(item?.errors ?? []), ...(enterErrors[row.key] ?? [])];
              const originalRow = row.original
                ? visibleStops.find((candidate) => candidate.pk === row.original?.pk)
                : undefined;
              const latText = (row.values.stop_lat ?? "").trim();
              const lonText = (row.values.stop_lon ?? "").trim();
              const lat = Number(latText);
              const lon = Number(lonText);
              const hasCoords =
                latText !== "" &&
                lonText !== "" &&
                Number.isFinite(lat) &&
                Number.isFinite(lon);
              return (
                <Fragment key={row.key}>
                  <tr
                    className={
                      rowErrors.length > 0
                        ? "border-b border-[var(--state-error-border)] bg-[var(--state-error-bg)]/50"
                        : "border-b border-[var(--ui-border)] last:border-0"
                    }
                  >
                    <td className="whitespace-nowrap px-2 py-0.5 align-top text-[var(--ui-text-muted)]">
                      {row.original && (
                        <input
                          type="checkbox"
                          checked={selected.has(row.original.pk)}
                          disabled={busy}
                          onChange={() => onToggleSelect(row.original?.pk ?? 0)}
                          aria-label="この行を選択"
                          className="mr-1 align-middle"
                        />
                      )}
                      <span className="tabular-nums">{rowIndex + 1}</span>
                      {badge !== null && (
                        <span
                          className={`ml-1 rounded px-1 text-[10px] ${
                            item?.action === "create"
                              ? "bg-[var(--state-success-bg)] text-[var(--state-success-text)]"
                              : item?.action === "update"
                                ? "bg-[var(--state-warning-bg)] text-[var(--state-warning-text)]"
                                : "bg-[var(--state-error-bg)] text-[var(--state-error-text)]"
                          }`}
                        >
                          {badge}
                        </span>
                      )}
                    </td>
                    {displayColumns.map((column) => {
                      const manual = row.values[column.name] ?? "";
                      const auto =
                        item !== undefined ? previewValueText(item.values[column.name]) : "";
                      const autoWhenEmpty = manual.trim() === "" ? auto : "";
                      const autoLabel = autoWhenEmpty !== "" ? `自動で設定: ${autoWhenEmpty}` : undefined;
                      if (column.options) {
                        const options = column.options;
                        const selected = options.find(
                          (option) => String(option.value) === manual,
                        );
                        const autoValue = column.autoSuggestion
                          ? auto !== ""
                            ? auto
                            : "0"
                          : null;
                        const autoOption = autoValue === null
                          ? undefined
                          : options.find((option) => String(option.value) === autoValue);
                        const autoDescription = autoOption?.label.split(": ")[1] ?? autoValue;
                        const emptyLabel = column.autoSuggestion
                          ? row.original
                            ? "未設定"
                            : auto !== ""
                              ? `自動 (${auto}: ${autoDescription})`
                              : "自動 (0: 停留所・のりば)"
                          : "未設定";
                        return (
                          <td key={column.name} data-stop-row={row.key} data-stop-column={column.name} className="px-1 py-0.5 align-top">
                            <select
                              aria-label={`${rowIndex + 1}行目 ${column.label}`}
                              value={manual}
                              disabled={!editable || busy}
                              onChange={(event) =>
                                setCell(row.key, column.name, event.target.value)
                              }
                              title={autoLabel}
                              className={`cell-input ${column.minWidth}`}
                            >
                              <option value="">{emptyLabel}</option>
                              {options.map((option) => (
                                <option key={option.value} value={String(option.value)}>
                                  {option.label}
                                </option>
                              ))}
                            </select>
                            {column.autoSuggestion && !row.original && autoWhenEmpty !== "" && selected === undefined && (
                              <span className="mt-0.5 block text-[10px] text-[var(--ui-accent)]">
                                自動
                              </span>
                            )}
                          </td>
                        );
                      }
                      return (
                        <td
                          key={column.name}
                          data-stop-row={row.key}
                          data-stop-column={column.name}
                          className={`px-1 py-0.5 align-top ${
                            column.name === "stop_name" ? "primary-col" : ""
                          } ${
                            column.name === "stop_lat" ? "whitespace-nowrap" : ""
                          }`}
                        >
                          <input
                            type="text"
                            aria-label={`${rowIndex + 1}行目 ${column.label}`}
                            value={manual}
                            disabled={!editable || busy}
                            readOnly={row.original !== undefined && column.name === "stop_id"}
                            autoComplete="off"
                            placeholder={autoWhenEmpty !== "" ? autoWhenEmpty : column.placeholder}
                            title={autoLabel}
                            onCompositionEnd={ime.onCompositionEnd}
                            onChange={(event) =>
                              setCell(row.key, column.name, event.target.value)
                            }
                            className={`cell-input ${
                              column.name === "stop_lat" || column.name === "stop_lon"
                                ? "w-28 text-right tabular-nums"
                                : "w-full"
                            } ${
                              column.name.endsWith("_id") ? "font-mono" : ""
                            } ${
                              autoWhenEmpty !== ""
                                ? "placeholder:text-[var(--ui-accent)] placeholder:italic"
                                : ""
                            } ${column.minWidth}`}
                          />
                          {/* 1 回の指定で緯度と経度の両方が決まるので、緯度の欄だけに出す */}
                          {column.name === "stop_lat" && (
                            <button
                              type="button"
                              onClick={() => setPickingKey(row.key)}
                              disabled={!editable || busy}
                              aria-label={`${rowIndex + 1}行目 地図から選ぶ`}
                              title="地図をクリックして緯度・経度を決めます"
                              className="ml-1 rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)] disabled:opacity-40"
                            >
                              地図から選ぶ
                            </button>
                          )}
                        </td>
                      );
                    })}
                    <td
                      className={`action-col whitespace-nowrap text-right align-top ${
                        rowErrors.length > 0 ? "!bg-[var(--state-error-bg)]" : ""
                      }`}
                    >
                      {row.original && originalRow ? (
                        <span className="row-actions inline-flex items-center gap-1 whitespace-nowrap">
                          {hasCoords && (
                            <Link
                              to={`/datasets/${datasetId}/map?focus_lat=${encodeURIComponent(
                                String(lat),
                              )}&focus_lon=${encodeURIComponent(
                                String(lon),
                              )}&focus_stop_id=${encodeURIComponent(
                                row.original.values.stop_id ?? "",
                              )}`}
                              aria-label="地図で見る"
                              title="地図で見る"
                              className="rounded border border-[var(--ui-border)] p-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
                            >
                              <Icon name="map" size={14} />
                            </Link>
                          )}
                          <button
                            type="button"
                            onClick={() => copyRow(row)}
                            disabled={!editable || busy}
                            aria-label="複製"
                            title="複製"
                            className="rounded border border-[var(--ui-border)] p-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
                          >
                            <Icon name="copy" size={14} />
                          </button>
                          <button
                            type="button"
                            onClick={() => onRequestDelete(originalRow)}
                            disabled={!editable || busy || dirty}
                            title={dirty ? "未保存の変更を反映または破棄してから削除してください" : "削除"}
                            aria-label="削除"
                            className="rounded border border-[var(--ui-border)] p-1 text-[var(--ui-text-muted)] hover:border-[var(--state-error-border)] hover:bg-[var(--state-error-bg)] hover:text-[var(--state-error-text)]"
                          >
                            <Icon name="trash" size={14} />
                          </button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => removeRow(row.key)}
                          disabled={!editable || busy}
                          aria-label={`${rowIndex + 1}行目を入力表から外す`}
                          className="rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
                        >
                          外す
                        </button>
                      )}
                    </td>
                  </tr>
                  {rowErrors.length > 0 && (
                    <tr className="border-b border-[var(--state-error-border)]">
                      <td
                        colSpan={displayColumns.length + 2}
                        className="bg-[var(--state-error-bg)] px-3 py-1 text-[var(--state-error-text)]"
                      >
                        {rowIndex + 1} 行目: {rowErrors.join(" / ")}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>

      {pickingRow && (
        <Suspense fallback={null}>
          <LocationPickerDialog
            open
            datasetId={datasetId}
            current={stopsRowLatLon(pickingRow.values)}
            initialCenter={pickingCenter()}
            label={pickingRow.values.stop_name ?? ""}
            excludePk={pickingRow.original?.pk ?? null}
            onCancel={closePicker}
            onPick={(value) => {
              // 入力欄へ戻すだけ。サーバへは「反映」か Enter で書く
              setCell(pickingRow.key, "stop_lat", String(value.lat));
              setCell(pickingRow.key, "stop_lon", String(value.lon));
              closePicker();
            }}
          />
        </Suspense>
      )}
    </div>
  );
}
