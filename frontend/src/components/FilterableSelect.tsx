import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { useFloatingDropdownStyle } from "../lib/useFloatingDropdownStyle";

/**
 * 入力して絞り込める選択欄。
 *
 * **候補が全部手元にある場合の検索。** `ReferencePicker`（GTFS 参照選択）は
 * 候補が多すぎて全件を持てない前提でサーバへ都度問い合わせるが、こちらは
 * 呼び出し側が既に持っている配列（例: 全路線）をその場でフィルタするだけで
 * よい場面向け。ネットワーク往復が無いので、入力のたびに絞り込める。
 *
 * 素の `<select>` は候補が数十〜百件を超えると目当ての 1 件を探しにくい。
 * 入力欄と一覧を重ね、文字を打つたびに部分一致で絞り込む。
 */

export interface FilterableOption {
  value: string | number;
  label: string;
}

interface FilterableSelectProps {
  options: FilterableOption[];
  /** 空文字列は「未選択（すべて）」を表す。 */
  value: string | number;
  onChange: (value: string) => void;
  /** 一覧の先頭に出す「未選択」の表示名。 */
  allLabel?: string;
  placeholder?: string;
  ariaLabel?: string;
  disabled?: boolean;
  id?: string;
  className?: string;
}

export function FilterableSelect({
  options,
  value,
  onChange,
  allLabel = "すべて",
  placeholder = "入力して絞り込む",
  ariaLabel,
  disabled = false,
  id,
  className = "",
}: FilterableSelectProps) {
  const [keyword, setKeyword] = useState("");
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const boxRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  // `overflow-x-auto` な祖先の中で開いても見切れないようにする
  // （`ReferencePicker` と同じ理由 / `useFloatingDropdownStyle` 参照）
  const dropdownStyle = useFloatingDropdownStyle(boxRef, open, "match-anchor");

  const selected = useMemo(
    () => options.find((option) => String(option.value) === String(value)) ?? null,
    [options, value],
  );

  const filtered = useMemo(() => {
    const normalized = keyword.trim().toLowerCase();
    if (!normalized) return options;
    return options.filter((option) => option.label.toLowerCase().includes(normalized));
  }, [options, keyword]);

  // 外側をクリックしたら閉じる（選ばずに離れられるように）
  //
  // 一覧は `document.body` へ Portal しているので、DOM 上は `boxRef` の
  // 子孫ではない。`listRef` も合わせて見ないと、一覧内のクリックが
  // 「外側」と判定されて選ぶ前に閉じてしまう。
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (boxRef.current?.contains(target)) return;
      if (listRef.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  // 「未選択」+ 絞り込み後の候補。キーボードで同じ順に選べるようにする
  const selectable = useMemo(
    () => [
      { value: "", label: allLabel },
      ...filtered.map((option) => ({
        value: String(option.value),
        label: option.label,
      })),
    ],
    [allLabel, filtered],
  );

  useEffect(() => {
    setActiveIndex(0);
  }, [keyword, open]);

  const pick = (next: string) => {
    onChange(next);
    setKeyword("");
    setOpen(false);
  };

  return (
    <div ref={boxRef} className={`relative ${className}`}>
      <input
        id={id}
        type="text"
        value={open ? keyword : (selected?.label ?? allLabel)}
        disabled={disabled}
        onChange={(event) => {
          setKeyword(event.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            if (!open) setOpen(true);
            else setActiveIndex((index) => Math.min(index + 1, selectable.length - 1));
            return;
          }
          if (event.key === "ArrowUp" && open) {
            event.preventDefault();
            setActiveIndex((index) => Math.max(index - 1, 0));
            return;
          }
          if (event.key === "Enter" && open) {
            event.preventDefault();
            const item = selectable[activeIndex];
            if (item) pick(item.value);
            return;
          }
          if (event.key === "Escape") setOpen(false);
        }}
        placeholder={placeholder}
        aria-expanded={open}
        aria-label={ariaLabel}
        className="w-full rounded border border-slate-300 bg-white px-2 py-1 text-sm disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900"
      />

      {open &&
        !disabled &&
        dropdownStyle &&
        createPortal(
          <ul
            ref={listRef}
            role="listbox"
            style={dropdownStyle}
            className="z-20 overflow-y-auto rounded border border-slate-300 bg-white py-1 text-sm shadow-lg dark:border-slate-700 dark:bg-slate-900"
          >
            <li>
              <button
                type="button"
                role="option"
                aria-selected={value === ""}
                onClick={() => pick("")}
                onMouseEnter={() => setActiveIndex(0)}
                className={`block w-full px-2 py-1 text-left ${
                  activeIndex === 0 || value === ""
                    ? "bg-sky-50 dark:bg-sky-950"
                    : "hover:bg-slate-100 dark:hover:bg-slate-800"
                }`}
              >
                {allLabel}
              </button>
            </li>
            {filtered.length === 0 && (
              <li className="px-2 py-1 text-slate-500 dark:text-slate-400">該当なし</li>
            )}
            {filtered.map((option, index) => (
              <li key={option.value}>
                <button
                  type="button"
                  role="option"
                  aria-selected={String(value) === String(option.value)}
                  onClick={() => pick(String(option.value))}
                  onMouseEnter={() => setActiveIndex(index + 1)}
                  className={`block w-full truncate px-2 py-1 text-left ${
                    activeIndex === index + 1
                      ? "bg-sky-50 dark:bg-sky-950"
                      : String(value) === String(option.value)
                        ? "bg-sky-50 dark:bg-sky-950"
                        : "hover:bg-slate-100 dark:hover:bg-slate-800"
                  }`}
                >
                  {option.label}
                </button>
              </li>
            ))}
          </ul>,
          document.body,
        )}
    </div>
  );
}
