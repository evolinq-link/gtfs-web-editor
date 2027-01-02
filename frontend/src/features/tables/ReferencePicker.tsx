import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { api } from "../../api/client";
import type { TableListResponse, TableRow, TableSpec } from "../../api/types";
import { useImeGuard } from "../../lib/imeEnter";
import { useFloatingDropdownStyle } from "../../lib/useFloatingDropdownStyle";
import { useTableSpecs } from "./useTableData";

/**
 * 参照先を選ぶ入力（UI 設計 6-1）。
 *
 * **ID を覚えて打たせない。** `stop_times` を便で絞るのに `trip_id` を暗記して
 * 打ち込むのは現実的でない。参照先のテーブルを検索して選ばせる。
 *
 * 全件を `<select>` に並べないのは、便や停留所が数千件になるためである
 * （設計書 C-4 と同じ理由）。**キーワードで引いて先頭 20 件だけ**出す。
 *
 * 値は GTFS ID（`trip_id` の値）を返す。内部 pk ではなく ID にするのは、
 * 絞り込みが URL に載ったときに人が読めること、他の画面（地図・表）から
 * 渡されるリンクと同じ形になることの 2 点のため。
 */

/** 候補として引く件数。多すぎると選べない。 */
const CANDIDATE_LIMIT = 20;
/** 入力から検索までの待ち時間（ミリ秒）。1 文字ごとに投げない。 */
const DEBOUNCE_MS = 250;

interface ReferencePickerProps {
  datasetId: number;
  /** 参照先のテーブル名（`trips` / `stops` など）。 */
  table: string;
  /** 検証プロファイル。列定義が版によって変わるため呼び出し側から渡す。 */
  profile?: string | undefined;
  /**
   * 返す値の種類。
   *
   * `gtfs_id` … 絞り込み（`trip_id=eq:T1`）。URL に載っても人が読める
   * `pk` … 編集の保存（`trip_id_pk`）。参照は内部 pk で書く（API 設計 6-1）
   */
  emit?: "gtfs_id" | "pk";
  value: string;
  /**
   * `value`（pk）が指す先の表示名。**既にある行を編集する場では必須に近い。**
   * 渡さないと `#10` のように内部 pk が出る。
   */
  valueLabel?: string | undefined;
  autoFocus?: boolean | undefined;
  candidateType?: number | undefined;
  excludePk?: number | undefined;
  onChange: (value: string) => void;
  /**
   * 選び終わったことを伝える。**選んだ値を引数で渡す。**
   *
   * 呼び出し側が state の更新を待たずに確定できるようにするため
   * （`onChange` 直後の state はまだ古い）。
   */
  onCommit?: (value: string) => void;
}

/** 行から「ID / 表示名」を作る。表示名の列はテーブルごとに違う。 */
function labelOf(row: TableRow, spec: TableSpec | undefined): { id: string; name: string } {
  const idColumn = spec?.primary_gtfs_id;
  const nameColumn = spec?.display_column;
  const idValue = idColumn ? row[idColumn] : undefined;
  const id =
    typeof idValue === "string"
      ? idValue
      : typeof idValue === "number"
        ? String(idValue)
        : "";
  const nameValue =
    nameColumn && nameColumn !== idColumn ? row[nameColumn] : undefined;
  const name = typeof nameValue === "string" ? nameValue : "";
  return { id, name };
}

export function ReferencePicker({
  datasetId,
  table,
  profile,
  emit = "gtfs_id",
  value,
  valueLabel,
  autoFocus,
  candidateType,
  excludePk,
  onChange,
  onCommit,
}: ReferencePickerProps) {
  const [keyword, setKeyword] = useState("");
  const [debounced, setDebounced] = useState("");
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<TableRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const ime = useImeGuard();
  const boxRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [resolvedLabel, setResolvedLabel] = useState<string | null>(null);
  // **表の `overflow-x-auto` に見切れさせない。** その祖先は仕様上
  // `overflow-y` も暗黙に `auto` になるため、素の `absolute` だと下や右が
  // 切れる（GTFS テーブル編集画面の中で開くたびに起きる）。`position: fixed`
  // で祖先の overflow から逃がす（`useFloatingDropdownStyle` 参照）。
  const dropdownStyle = useFloatingDropdownStyle(boxRef, open, 288);

  const specs = useTableSpecs(profile);
  const spec = useMemo(
    () => specs.data?.tables.find((item) => item.table === table),
    [specs.data, table],
  );

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(keyword.trim()), DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [keyword]);

  /** 入力を閉じるときに検索語も戻す（次に開いたとき古い候補・語が残らない）。 */
  const closePicker = useCallback(() => {
    setOpen(false);
    setKeyword("");
    setDebounced("");
    setLoading(false);
    setError(false);
  }, []);

  // 候補の取得。**開いている間だけ引く**（表を開いただけで叩かない）
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    let active = true;
    setLoading(true);
    setRows([]);
    setError(false);

    api
      // **URL に使う名前は spec の `resource`。** テーブル名と違うものがある
      // （`stop_times` → `stop-times`）
      .get<TableListResponse>(`/api/datasets/${datasetId}/${spec?.resource ?? table}`, {
        query: {
          q: debounced || undefined,
          location_type: candidateType === undefined ? undefined : "eq:" + candidateType,
          page_size: CANDIDATE_LIMIT,
          sort: spec?.primary_gtfs_id ?? undefined,
        },
        signal: controller.signal,
      })
      .then((response) => {
        if (!active || controller.signal.aborted) return;
        setRows(response.items.filter((row) => row.pk !== excludePk));
      })
      .catch((cause: unknown) => {
        if (!active || controller.signal.aborted) return;
        if (cause instanceof DOMException && cause.name === "AbortError") return;
        setError(true);
      })
      .finally(() => {
        if (active && !controller.signal.aborted) setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [open, debounced, datasetId, table, spec?.resource, spec?.primary_gtfs_id, candidateType, excludePk]);

  // 外側をクリックしたら閉じる（選ばずに離れられるように）
  //
  // **一覧は `document.body` へ Portal しているので、DOM 上は `boxRef` の
  // 子孫ではない。** `listRef` も合わせて見ないと、一覧内のクリックが
  // 「外側」と判定されて選ぶ前に閉じてしまう。
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (boxRef.current?.contains(target)) return;
      if (listRef.current?.contains(target)) return;
      closePicker();
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open, closePicker]);

  /**
   * 選んだ行の表示名。
   *
   * `pk` を保存する場では、入力欄に `4535` と出しても意味が分からない。
   * 選んだ時点の表示名を覚えておき、それを出す（候補の再検索で候補一覧から
   * 消えても表示が崩れないように、`rows` に依存させない）。
   */
  const [pickedLabel, setPickedLabel] = useState<string | null>(null);

  useEffect(() => {
    setActiveIndex(0);
  }, [rows]);

  // 行編集を始めた直後に先頭の参照欄へフォーカスしても、値の末尾へ
  // スクロールして先頭が見切れないようにする。
  useEffect(() => {
    if (!autoFocus) return;
    const input = inputRef.current;
    if (input) input.scrollLeft = 0;
  }, [autoFocus]);

  // 新規行の自動提案などで値だけが入った場合、`valueLabel` が無くても
  // 参照先の行を引いて名前を表示する（内部 pk の「#18」を出さない）。
  useEffect(() => {
    if (
      emit !== "pk" ||
      value === "" ||
      pickedLabel !== null ||
      valueLabel !== undefined ||
      !spec?.resource
    ) {
      setResolvedLabel(null);
      return;
    }
    const controller = new AbortController();
    api
      .get<TableRow>(`/api/datasets/${datasetId}/${spec.resource}/${value}`, {
        signal: controller.signal,
      })
      .then((row) => {
        if (controller.signal.aborted) return;
        const { id, name } = labelOf(row, spec);
        const label =
          name && name !== id ? (id ? name + " / " + id : name) : id || name;
        setResolvedLabel(label || null);
      })
      .catch(() => {
        if (!controller.signal.aborted) setResolvedLabel(null);
      });
    return () => controller.abort();
  }, [datasetId, emit, pickedLabel, spec, value, valueLabel]);

  const pick = (row: TableRow) => {
    const { id, name } = labelOf(row, spec);
    const next = emit === "pk" ? String(row.pk) : id;
    setPickedLabel(
      name && name !== id ? (id ? name + " / " + id : name) : id || name || "（名称未設定）",
    );
    onChange(next);
    closePicker();
    onCommit?.(next);
  };

  /**
   * 入力欄に出す文字。
   *
   * **内部 pk を人に見せない。** 既にある行を編集するとき、選び直していない
   * あいだは `pickedLabel` が無い。呼び出し側が渡す `valueLabel`（その行が
   * 参照している先の表示名）がここで効く。これが無いと「運行日 ID: #10」
   * のように pk が出て、何を指しているのか分からない。
   */
  const shownValue =
    emit === "pk"
      ? value === ""
        ? ""
        : (pickedLabel ?? valueLabel ?? resolvedLabel ?? "（選択済み）")
      : value;
  // 入力中（デバウンス待ちを含む）は「該当なし」を出さない。古い候補も隠す
  const searching = open && (loading || keyword.trim() !== debounced);

  return (
    <div ref={boxRef} className="relative inline-block">
      {emit === "pk" && value && (
        <span className="mb-1 block break-words text-sm">現在の選択: {shownValue}</span>
      )}
      <input
        ref={inputRef}
        autoFocus={autoFocus}
        value={open ? keyword : shownValue}
        title={!open ? shownValue : undefined}
        onCompositionEnd={ime.onCompositionEnd}
        onChange={(event) => {
          const next = event.target.value;
          if (!open || next.trim() !== debounced) setLoading(true);
          setKeyword(next);
          setOpen(true);
        }}
        onClick={() => {
          if (!open) {
            setOpen(true);
            setLoading(true);
          }
        }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            if (!open) {
              setOpen(true);
              setLoading(true);
            } else if (rows.length > 0) {
              setActiveIndex((index) => Math.min(index + 1, rows.length - 1));
            }
            return;
          }
          if (event.key === "ArrowUp" && open && rows.length > 0) {
            event.preventDefault();
            setActiveIndex((index) => Math.max(index - 1, 0));
            return;
          }
          if (event.key === "Escape" && open) {
            event.stopPropagation();
            closePicker();
            return;
          }
          if (event.key === "Enter") {
            // 日本語変換の確定 Enter を「候補の選択」に使わない
            if (!ime.isCommitKey(event)) return;
            const activeRow = open ? rows[activeIndex] : undefined;
            if (activeRow) {
              event.preventDefault();
              pick(activeRow);
              return;
            }
            // 入力した文字列をそのまま値にする逃げ道（ID が分かっている場合）
            // pk を保存する場では使わせない（数字を暗記させない）
            if (open && keyword && emit === "gtfs_id") {
              event.preventDefault();
              onChange(keyword);
              closePicker();
              onCommit?.(keyword);
            }
          }
        }}
        placeholder={spec ? `${spec.label}を検索` : "検索"}
        aria-expanded={open}
        aria-label={spec ? `${spec.label}を選ぶ` : "参照先を選ぶ"}
        className="reference-picker-input w-44 max-w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
      />

      {open &&
        dropdownStyle &&
        createPortal(
          <ul
            ref={listRef}
            style={dropdownStyle}
            className="z-20 overflow-y-auto rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] py-1 text-xs shadow-lg bg-[var(--ui-surface)]"
            role="listbox"
          >
            {searching && <li className="px-2 py-1 text-[var(--ui-text-muted)]">検索中…</li>}
            {!searching && error && (
              <li className="px-2 py-1 text-[var(--state-error-text)]">
                  候補を取得できませんでした。
                  {emit === "gtfs_id" && "ID を直接入力できます。"}
              </li>
            )}
            {!searching && !error && rows.length === 0 && (
              <li className="px-2 py-1 text-[var(--ui-text-muted)]">
                該当なし
                {keyword.trim() && `（「${keyword.trim()}」）`}
                {spec && spec.keyword_search_columns.length > 0 && (
                  <span className="block text-[var(--ui-disabled-text)]">
                    検索対象: {spec.keyword_search_columns.join(" / ")}
                  </span>
                )}
              </li>
            )}
            {!searching && !error && rows.map((row, index) => {
              const { id, name } = labelOf(row, spec);
              const primary =
                (spec?.display_is_name === false ? id : name || id) ||
                name ||
                id ||
                "（名称未設定）";
              const secondary =
                id && primary !== id ? id : !id && name ? null : name || null;
              const selectable = emit === "pk" || id !== "";
              return (
                <li key={row.pk}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={id !== "" && value === id}
                    disabled={!selectable}
                    onClick={() => pick(row)}
                    onMouseEnter={() => setActiveIndex(index)}
                    className={`flex w-full items-baseline gap-2 px-2 py-1 text-left ${
                      index === activeIndex
                        ? "bg-[var(--ui-accent-soft)]"
                        : id !== "" && value === id
                          ? "bg-[var(--ui-accent-soft)]"
                          : "hover:bg-[var(--ui-surface-subtle)]"
                    } disabled:cursor-not-allowed disabled:opacity-50`}
                  >
                    {/* 表と同じ規則で主従を決める（参照先の spec が持つ） */}
                    <span className="truncate font-medium">{primary}</span>
                    {secondary && (
                      <span className="truncate text-xs text-[var(--ui-text-muted)]">
                        {secondary}
                      </span>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>,
          document.body,
        )}
    </div>
  );
}
