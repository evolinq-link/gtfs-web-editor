import { useCallback, useEffect, useId, useRef } from "react";
import { Link } from "react-router-dom";

import type { ColumnSpec, TableRow, TableSpec } from "../../api/types";
import { SkeletonRows } from "../../components/Skeleton";
import { Icon } from "../../components/Icon";
import { enumOptionLabel } from "../../lib/enumOption";
import { useImeGuard } from "../../lib/imeEnter";
import { ReferencePicker } from "./ReferencePicker";
import { referenceParts } from "./referenceValue";
import { readingFixPath } from "../readings/readingLink";
import { useTableSpecs } from "./useTableData";
import type { EditState } from "./useRowEditing";

/**
 * GTFS テーブルの表（UI 設計 6-1）。
 *
 * **19 テーブルすべてをこの 1 コンポーネントで描く。** 列・型・ラベル・
 * 必須区分は `spec` から受け取る。テーブルごとに画面を書かない。
 *
 * 行単位で編集する（UI 設計 1-2 / 6-2）。セル単位の即時保存にしないのは、
 * GTFS の 1 行は列どうしに整合（到着 ≦ 出発など）があり、途中の状態を
 * 保存すると壊れた行が残るためである。読み仮名だけは例外で即時保存にしている
 * （S-11 / UI 設計 1-4）。
 */

interface DataTableProps {
  spec: TableSpec;
  /** 検証プロファイル。参照先の spec を引くために使う。 */
  profile?: string | undefined;
  rows: TableRow[];
  visibleColumns: string[];
  sort: string;
  onSortChange: (sort: string) => void;
  datasetId: number;
  /** 初回取得中（表示する行がまだ無い）。空行メッセージの代わりに骨格行を出す。 */
  isLoading: boolean;
  /** 既存の行を表示したまま再取得中。 */
  refreshing?: boolean;

  // --- 編集（M6 / UI 設計 6-2）---------------------------------------------
  /** 編集中の行。null なら閲覧のみ。 */
  edit?: EditState | null;
  canEdit?: boolean;
  onStartEdit?: (row: TableRow) => void;
  onChangeCell?: (column: ColumnSpec, value: string) => void;
  onSave?: () => void;
  onCopyStop?: ((row: TableRow) => void) | undefined;
  canSave?: boolean;
  onCancelEdit?: () => void;
  onRequestDelete?: (row: TableRow) => void;
  saving?: boolean;
  /** 新規行を入力中か（`edit` が新規行を指している）。 */
  creating?: boolean;
  /**
   * 編集できない理由（`null` なら編集できる）。
   *
   * **ボタンを消さずに理由を出す。** 消すと「編集機能が無い」と受け取られる
   * （`lib/permissionReason.ts`）。
   */
  editReason?: string | null;
  /**
   * 座標を地図から選ぶ（`null` なら出さない）。
   *
   * **数字を打つのは位置の指定に向かない。** 桁を 1 つ間違えた座標は地図で
   * 見るまで気付けない（`LocationPickerDialog`）。
   */
  onPickLocation?: (() => void) | null;

  /**
   * 形状（Shape）を持たない便に「形状を作成」を出す（`trips` 専用 / 要件21）。
   *
   * **形状は便に対して割り当てるもの。** 便の一覧からその場で作れないと、
   * 一度 Trip Editor を開いてからでないと経路を作れず遠回りになる。
   */
  onCreateShapeForTrip?: ((row: TableRow) => void) | undefined;

  /** この便を複製する（`trips` 専用）。白紙から埋めるより早いことが多い（要件18）。 */
  onCopyTrip?: ((row: TableRow) => void) | undefined;

  /**
   * まとめて削除するための選択（UI 設計 6-1）。
   *
   * **選択は行の pk で持つ。** 表示中の行だけを対象にする（ページを跨いだ
   * 選択は「何を消すのか」が見えなくなる）。
   */
  selected?: Set<number>;
  onToggleSelect?: (pk: number) => void;
  onToggleAll?: (pks: number[]) => void;
  /** 検索・絞り込みで 0 件になったときの案内。 */
  emptyMessage?: string;
  onClearSearch?: (() => void) | undefined;
}

/**
 * 地図へ飛ぶリンク（UI 設計 6-1 の 🗺）。
 *
 * ジオメトリを持つ行にだけ出す。stops は座標そのもの、trips / routes は
 * 地図側の絞り込みに渡して該当だけを描かせる。
 */
function mapLinkFor(
  spec: TableSpec,
  row: TableRow,
  datasetId: number,
): string | null {
  const base = `/datasets/${datasetId}/map`;
  switch (spec.table) {
    case "stops": {
      const lat = row["stop_lat"];
      const lon = row["stop_lon"];
      const stopId = row["stop_id"];
      if (typeof lat !== "number" || typeof lon !== "number") return null;
      if (typeof stopId !== "string" || stopId === "") {
        return `${base}?focus_lat=${lat}&focus_lon=${lon}`;
      }
      return `${base}?focus_lat=${lat}&focus_lon=${lon}&focus_stop_id=${encodeURIComponent(stopId)}`;
    }
    case "trips": {
      const route = row["route_id"];
      const routePk =
        route && typeof route === "object"
          ? (route as { pk?: number }).pk
          : undefined;
      return routePk !== undefined
        ? `${base}?route_pk=${routePk}&trip_pk=${row.pk}`
        : `${base}?trip_pk=${row.pk}`;
    }
    case "routes":
      return `${base}?route_pk=${row.pk}`;
    case "shapes":
      // 形状の「地図で見る」は Shape Editor へ送る。線を見る画面と
      // 直す画面が同じであるほうが操作が短い（UI 設計 8章）
      return `/datasets/${datasetId}/shapes/${row.pk}`;
    default:
      return null;
  }
}

/**
 * セルの表示文字列。
 *
 * 列の型は spec が持つが、値は JSON なので実行時の型で分岐する。
 * `String(unknown)` は object に対して `[object Object]` になるため、
 * 型ごとに明示的に変換する。
 */
function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "はい" : "いいえ";
  if (typeof value === "number") return String(value);
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

/** セルの全文ツールチップ。省略・折り返しで読み切れないときに値を見せる。 */
function cellTitle(
  column: ColumnSpec,
  row: TableRow,
  targetSpec: TableSpec | undefined,
): string | undefined {
  const value = row[column.name];
  if (column.references && value && typeof value === "object") {
    const { primary, secondary } = referenceParts(
      value as Record<string, unknown>,
      targetSpec,
    );
    const text = secondary ? `${primary} / ${secondary}` : primary;
    return text || undefined;
  }
  const text = formatValue(value);
  return text === "" ? undefined : text;
}

/** 列挙値はラベルに置き換える（`0` ではなく「停留所・のりば」）。 */
function enumLabel(column: ColumnSpec, value: unknown): string | null {
  if (column.enum_values.length === 0 || value === null || value === undefined)
    return null;
  const text = formatValue(value);
  const found = column.enum_values.find((item) => String(item.value) === text);
  return found ? found.label : null;
}

interface CellProps {
  column: ColumnSpec;
  row: TableRow;
  spec: TableSpec;
  datasetId: number;
  /** 参照先の spec（どの列が ID でどの列が名前かを知るため）。 */
  targetSpec?: TableSpec | undefined;
}

/** 参照先の専用画面。持たない参照はリンクにしない。 */
function referenceDetailPath(
  referenceTable: string | null,
  pk: unknown,
  datasetId: number,
): string | null {
  if (typeof pk !== "number") return null;
  switch (referenceTable) {
    case "services":
      return `/datasets/${datasetId}/services/${pk}`;
    case "trips":
      return `/datasets/${datasetId}/trips/${pk}`;
    case "shapes":
      return `/datasets/${datasetId}/shapes/${pk}`;
    default:
      return null;
  }
}

function isNumericColumn(column: ColumnSpec): boolean {
  return [
    "integer",
    "float",
    "latitude",
    "longitude",
    "currency_amount",
    "time",
  ].includes(column.type);
}

function Cell({ column, row, spec, datasetId, targetSpec }: CellProps) {
  // --- 参照列（API 設計 6-1）------------------------------------------------
  if (column.references) {
    const expanded = row[column.name];
    const rawKey = Object.keys(row).find(
      (key) =>
        key.startsWith("raw_") && key.includes(column.name.replace(/_id$/, "")),
    );
    const raw = rawKey ? row[rawKey] : undefined;

    if (expanded && typeof expanded === "object") {
      const value = expanded as Record<string, unknown>;
      const { primary, secondary } = referenceParts(value, targetSpec);
      const path = referenceDetailPath(
        column.reference_table,
        value["pk"],
        datasetId,
      );

      // **名前を主に、ID を小さく添える。** どちらも失わない
      const body = (
        <>
          {primary}
          {secondary && (
            <span className="ml-1 text-xs text-[var(--ui-text-muted)]">
              {secondary}
            </span>
          )}
        </>
      );

      return path ? (
        <Link
          to={path}
          className="text-[var(--ui-text)] hover:text-[var(--ui-accent)] hover:underline"
        >
          {body}
        </Link>
      ) : (
        <span>{body}</span>
      );
    }

    // **壊れた参照を空欄で見せない**（UI 設計 6-3 / 設計書 D-1 原則2）
    if (typeof raw === "string" && raw) {
      return (
        <span
          className="inline-flex items-center gap-1 text-[var(--state-warning-text)]"
          title={`この ID は参照先に存在しません（Validation で確認できます）: ${raw}`}
        >
          <Icon name="alertTriangle" size={14} />
          {raw}
          <span className="text-xs">(未解決)</span>
        </span>
      );
    }
    return <span className="text-[var(--ui-disabled-text)]">—</span>;
  }

  const value = row[column.name];

  // **trips 自身の ID 列は Trip Editor（`/trips/{pk}`）へのリンクにする。**
  // 停車列の並べ替え・複製・複数選択削除は表の行編集では届かず、専用画面
  // でしか行えない。✎ アイコンと同じ行き先を、主に見る ID の列自体からも
  // 開けるようにする（行き止まりを作らない）
  if (
    spec.table === "trips" &&
    column.name === spec.primary_gtfs_id &&
    typeof value === "string"
  ) {
    return (
      <Link
        to={`/datasets/${datasetId}/trips/${row.pk}`}
        className="font-mono text-[var(--ui-text)] hover:text-[var(--ui-accent)] hover:underline"
      >
        {value}
      </Link>
    );
  }

  // --- 読み仮名（設計書 A-5-4）---------------------------------------------
  const readingRequired = spec.reading_fields.find(
    (item) => item.field === column.name,
  );
  if (readingRequired) {
    const reading = row.readings?.[column.name]?.["ja-Hrkt"];
    return (
      <span>
        <span>{formatValue(value)}</span>
        {reading ? (
          <span className="ml-1 text-xs text-[var(--ui-text-muted)]">
            （{reading}）
          </span>
        ) : (
          // 行ごとの橙色表示は集計バナーへ集約し、セル内は小さな橙ドットだけにする。
          <Link
            to={readingFixPath(datasetId, spec.table, column.name, row.pk)}
            className="ml-1 inline-flex align-middle"
            aria-label="読み仮名が未設定です"
            title={`読み仮名（ja-Hrkt）が未設定です（${readingRequired.reading_requirement}）。クリックで読み仮名の画面を開きます`}
          >
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-[var(--state-warning-text)]" />
          </Link>
        )}
      </span>
    );
  }

  const label = enumLabel(column, value);
  if (label !== null) {
    return (
      <span title={`${column.name} = ${formatValue(value)}`}>
        {label}
        <span className="ml-1 text-xs text-[var(--ui-disabled-text)]">
          ({formatValue(value)})
        </span>
      </span>
    );
  }

  // --- 色（一覧でも色そのものを見せる）--------------------------------------
  // **`E60012` を読んで色を思い浮かべられる人はいない。** 路線色は乗客の目に
  // 入る値なので、一覧の時点で見えるようにする。値も残す（貼り付け元になる）
  if (column.type === "color") {
    const hex = typeof value === "string" ? value.replace(/^#/, "") : "";
    if (!/^[0-9a-fA-F]{6}$/.test(hex))
      return <span className="text-[var(--ui-disabled-text)]">—</span>;
    return (
      <span className="inline-flex items-center gap-1">
        <span
          aria-hidden
          style={{ backgroundColor: `#${hex}` }}
          className="inline-block h-3.5 w-3.5 rounded border border-[var(--ui-border)]"
        />
        <span className="font-mono text-xs">{hex.toUpperCase()}</span>
      </span>
    );
  }

  const text = formatValue(value);
  if (column.type === "date" && /^\d{8}$/.test(text)) {
    const parts = [text.slice(0, 4), text.slice(4, 6), text.slice(6)];
    return (
      <time dateTime={parts.join("-")} className="tabular-nums whitespace-nowrap">
        {parts.join("/")}
      </time>
    );
  }
  if (column.type === "latitude" || column.type === "longitude") {
    const numberValue = typeof value === "number" ? value : Number(value);
    if (value !== null && value !== "" && Number.isFinite(numberValue)) {
      return <span className="tabular-nums">{numberValue.toFixed(6)}</span>;
    }
  }
  if (column.type === "time" && typeof value === "string" && /^\d{1,2}:\d{2}(:\d{2})?$/.test(value)) {
    const [hour = "0", minute = "0", second = "0"] = value.split(":");
    return (
      <span className="font-mono tabular-nums whitespace-nowrap">
        {`${hour.padStart(2, "0")}:${minute}:${second.padStart(2, "0")}`}
      </span>
    );
  }
  const isNumeric = [
    "integer",
    "float",
    "latitude",
    "longitude",
    "currency_amount",
  ].includes(column.type);
  return (
    <span
      className={`${isNumeric ? "tabular-nums" : ""} ${
        column.name === spec.primary_gtfs_id ? "font-mono text-[var(--ui-text-muted)]" : ""
      }`}
    >
      {formatValue(value)}
    </span>
  );
}

/**
 * 参照列がいま指している先の表示名（編集欄に pk を出さないため）。
 *
 * 表示のときと同じ組み立て（`referenceParts`）を使う。編集を始めた瞬間に
 * 表示が「平日・土日祝」から「#10」へ変わると、同じ値なのに別物に見える。
 */
function referenceLabelOf(
  column: ColumnSpec,
  row: TableRow,
  targetSpec: TableSpec | undefined,
): string | undefined {
  if (!column.references) return undefined;
  const expanded = row[column.name];
  if (!expanded || typeof expanded !== "object") return undefined;
  const { primary, secondary } = referenceParts(expanded as Record<string, unknown>, targetSpec);
  return secondary ? primary + " / " + secondary : primary;
}

interface EditCellProps {
  stopType?: string | undefined;
  rowPk?: number | undefined;
  column: ColumnSpec;
  /** 参照先の候補を引くために要る。 */
  datasetId: number;
  profile?: string | undefined;
  value: string;
  /** 参照列がいま指している先の表示名（pk を出さないため）。 */
  valueLabel?: string | undefined;
  error: string | undefined;
  /** 行の編集を始めた直後に最初の欄へフォーカスする。 */
  autoFocus?: boolean;
  onChange: (value: string) => void;
  onSave: () => void;
  onCancel: () => void;
}

/**
 * 色の入力（`route_color` / `route_text_color`）。
 *
 * **16 進数を打たせても、出来上がりの色は想像できない。** `E60012` が赤なのか
 * 緑なのかは見るまで分からず、路線色は乗客の目に入る値である。ブラウザの色
 * 選択ダイアログ（`input[type=color]`）を主にする。
 *
 * **それでも 16 進数の欄は残す。** 事業者のデザイン規定に「`E60012`」と
 * 書かれている場合、選択ダイアログで同じ色を作ることはできない。貼り付け
 * られる欄がなければ**正確な色を入れる手段が無くなる**。
 *
 * 3 つの約束を守る。
 *
 *   1. GTFS は `#` を付けずに書く（`E60012`）。ダイアログは `#` を要求するので
 *      境界でだけ付け外しする。値は大文字に寄せる（サーバの正規化と同じ）
 *   2. **空欄には意味がある。** GTFS では `route_color` の既定が白、
 *      `route_text_color` の既定が黒である。色選択ダイアログは空を表せない
 *      （必ず何かの色になる）ため、**空欄のまま開いても値を書き込まない**
 *   3. 「空にする」を用意する。一度色を選ぶと二度と未設定へ戻せない、を作らない
 */
function ColorCell({
  value,
  error,
  autoFocus,
  onChange,
  onKeyDown,
}: {
  value: string;
  error: string | undefined;
  autoFocus: boolean;
  onChange: (value: string) => void;
  onSave: () => void;
  onCancel: () => void;
  onKeyDown: (event: React.KeyboardEvent) => void;
}) {
  const hex = value.trim().replace(/^#/, "");
  const valid = /^[0-9a-fA-F]{6}$/.test(hex);
  // 未設定のときダイアログが開く色。白から始める（route_color の既定色）
  const swatch = valid ? `#${hex}` : "#FFFFFF";

  return (
    <span className="block min-w-[9rem]">
      <span className="flex items-center gap-1">
        <input
          type="color"
          value={swatch}
          onChange={(event) =>
            onChange(event.target.value.replace(/^#/, "").toUpperCase())
          }
          // ダイアログを開くだけの操作で保存・取消が走らないようにする
          onKeyDown={onKeyDown}
          title="クリックで色を選びます"
          aria-label="色を選ぶ"
          className={`h-7 w-9 shrink-0 cursor-pointer rounded border bg-transparent p-0.5 ${
            error
              ? "border-[var(--state-error-text)]"
              : "border-[var(--ui-border)]"
          }`}
        />
        <input
          value={hex}
          autoFocus={autoFocus}
          onChange={(event) =>
            onChange(event.target.value.replace(/^#/, "").toUpperCase())
          }
          onKeyDown={onKeyDown}
          placeholder="未設定"
          maxLength={7}
          spellCheck={false}
          title="規定の色番号を貼り付けられます（例: E60012）"
          className={`w-20 rounded border px-1 py-0.5 font-mono text-sm uppercase bg-[var(--ui-surface)] ${
            error
              ? "border-[var(--state-error-text)]"
              : "border-[var(--ui-border)]"
          }`}
        />
        {hex !== "" && (
          <button
            type="button"
            onClick={() => onChange("")}
            title="未設定に戻します（GTFS の既定色になります）"
            className="shrink-0 rounded border border-[var(--ui-border)] px-1 text-xs text-[var(--ui-text-muted)] hover:bg-[var(--ui-surface-subtle)] border-[var(--ui-border)] text-[var(--ui-text)] hover:bg-[var(--ui-surface-subtle)]"
          >
            空に
          </button>
        )}
      </span>
      {error && (
        <span className="mt-0.5 block text-[10px] text-[var(--state-error-text)]">
          {error}
        </span>
      )}
    </span>
  );
}

/**
 * 「地図から選ぶ」への入口。**緯度の欄の下にだけ出す。**
 *
 * 経度の下にも同じボタンを出すと、同じダイアログへの入口が 2 つ並ぶ。
 * 1 回の指定で緯度と経度の両方が決まるので、入口も 1 つにする。
 */
function PickLocationButton({
  column,
  onPick,
}: {
  column: ColumnSpec;
  onPick: (() => void) | null;
}) {
  if (onPick === null || column.type !== "latitude") return null;
  return (
    <button
      type="button"
      onClick={onPick}
      title="地図をクリックして緯度・経度を決めます"
      className="mt-0.5 block rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
    >
      地図から選ぶ
    </button>
  );
}

/**
 * 編集中のセル。
 *
 * 列挙は選択肢、それ以外は入力欄にする。**入力方法を spec の型から決める**
 * ので、テーブルごとにフォームを書かない（API 設計 6-10 の目的）。
 */
function EditCell({
  stopType,
  rowPk,
  column,
  datasetId,
  profile,
  value,
  valueLabel,
  error,
  autoFocus = false,
  onChange,
  onSave,
  onCancel,
}: EditCellProps) {
  // 変換確定の Enter で保存しない（lib/imeEnter.ts に理由を書いた）
  const ime = useImeGuard();

  const shared = {
    value,
    // **欄に名前を付ける。** 行の中の入力欄は見出しと離れていて、読み上げでは
    // 何の欄か分からない（`label` 要素を置く場所が無いので aria-label で持つ）
    "aria-label": column.label,
    "aria-invalid": error ? true : undefined,
    // **編集を始めたら最初の欄にフォーカスする。** ボタンにフォーカスが
    // 残ったままだと、キーボードだけで入力も取消もできない
    autoFocus,
    onCompositionEnd: ime.onCompositionEnd,
    onKeyDown: (event: React.KeyboardEvent) => {
      // Enter で保存、Esc で取消（UI 設計 6-2）
      if (event.key === "Enter") {
        if (!ime.isCommitKey(event)) return;
        event.preventDefault();
        onSave();
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onCancel();
      }
    },
    className: `cell-input w-full text-sm ${
      column.type === "date" ? "min-w-[9.5rem]" : ""
    } ${
      ["integer", "float", "latitude", "longitude", "currency_amount", "time"].includes(
        column.type,
      )
        ? "text-right tabular-nums"
        : ""
    } ${column.name === "stop_id" || column.name.endsWith("_id") ? "font-mono" : ""}`,
  };

  // **色は選ばせる。** 16 進数を打たせても、出来上がりの色は想像できない
  if (column.type === "color") {
    return (
      <ColorCell
        value={value}
        error={error}
        autoFocus={autoFocus}
        onChange={onChange}
        onSave={onSave}
        onCancel={onCancel}
        onKeyDown={shared.onKeyDown}
      />
    );
  }

  // **参照列は内部 pk を入力させない。** 数字を暗記させない（UI 設計 6-1）
  if (column.references && column.reference_table) {
    const parentStop = column.name === "parent_station" && column.reference_table === "stops";
    const canClear = parentStop && ["", "0", "1"].includes(stopType ?? "");
    return (
      <span className="block min-w-[7rem]">
        {parentStop && stopType === "1" ? (
          <span>駅・ターミナルには親を設定できません。</span>
        ) : <ReferencePicker
          key={parentStop ? stopType : undefined}
          candidateType={parentStop ? (stopType === "4" ? 0 : 1) : undefined}
          excludePk={parentStop ? rowPk : undefined}
          datasetId={datasetId}
          table={column.reference_table}
          profile={profile}
          emit="pk"
          autoFocus={autoFocus}
          value={value}
          valueLabel={valueLabel}
          onChange={onChange}
        />}
        {canClear && value && (
          <button type="button" className="block underline" onClick={() => onChange("")}>
            親の指定を解除
          </button>
        )}
        {error && (
          <span className="block text-xs text-[var(--state-error-text)]">
            {error}
          </span>
        )}
      </span>
    );
  }

  const isWeekday = /^(monday|tuesday|wednesday|thursday|friday|saturday|sunday)$/.test(
    column.name,
  );
  // 列挙は選択中のラベルを省略させない。select は文字サイズを少し小さくし、
  // 一番長い選択肢が収まる幅を確保する（例: 「2. 電話予約が必要」）。
  const enumTextWidth = Math.max(
    0,
    ...column.enum_values.map((item) =>
      [...enumOptionLabel(item)].reduce(
        (width, char) => width + (char.charCodeAt(0) > 0x2e80 ? 12 : 7),
        0,
      ),
    ),
  );
  const minWidth =
    column.type === "date"
      ? "min-w-[8.5rem]"
      : isWeekday
        ? "min-w-[3.75rem]"
        : column.enum_values.length > 0
          ? "min-w-[4.5rem]"
          : column.type === "time"
            ? "min-w-[6rem]"
            : "min-w-[5.5rem]";

  return (
    <span
      className={`block ${minWidth}`}
      style={
        column.enum_values.length > 0
          ? { minWidth: `${Math.max(72, enumTextWidth + 24)}px` }
          : undefined
      }
    >
      {column.enum_values.length > 0 ? (
        <select
          {...shared}
          className={shared.className.replace("text-sm", "text-xs")}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="" disabled={column.requirement === "必須"}>
            {column.requirement === "必須" ? "選択" : "（なし）"}
          </option>
          {/* **値を先に置く。** `3` の 1 打で選べるようにするため
              （`lib/enumOption.ts` に理由を書いた） */}
          {column.enum_values.map((item) => (
            <option key={String(item.value)} value={String(item.value)}>
              {enumOptionLabel(item)}
            </option>
          ))}
        </select>
      ) : (
        <>
          <input
            {...shared}
            type={column.type === "date" ? "date" : "text"}
            value={column.type === "date" && /^\d{8}$/.test(value)
              ? [value.slice(0, 4), value.slice(4, 6), value.slice(6)].join("-") : value}
            // **候補は出すが値は制限しない**（`suggestions` は enum ではない）。
            // タイムゾーンのように「実際に使うのはほぼ 1 つだが仕様上は
            // IANA の全ゾーンが正当」な列のため（spec の suggestions）
            list={
              column.suggestions.length > 0
                ? `suggest-${column.name}`
                : undefined
            }
            onChange={(event) => onChange(column.type === "date"
              ? event.target.value.replaceAll("-", "") : event.target.value)}
            placeholder={
              column.type === "time"
                ? "HH:MM:SS"
                : column.type === "date"
                  ? "YYYYMMDD"
                  : (column.suggestions[0] ?? "")
            }
          />
          {column.suggestions.length > 0 && (
            <datalist id={`suggest-${column.name}`}>
              {column.suggestions.map((item) => (
                <option key={item} value={item} />
              ))}
            </datalist>
          )}
        </>
      )}
      {column.type === "time" && <span className="block text-xs">例 25:30:00</span>}
      {column.type === "date" && <span className="block text-xs">年・月・日</span>}
      {column.type === "latitude" && <span className="block text-xs">小数・−90〜90</span>}
      {column.type === "longitude" && <span className="block text-xs">小数・−180〜180</span>}
      {error && (
        <span className="mt-0.5 block text-xs text-[var(--state-error-text)]">
          {error}
        </span>
      )}
    </span>
  );
}

function RowMenu({ onDelete }: { onDelete: () => void }) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  return <>
    <button
      ref={trigger}
      type="button"
      popoverTarget={id}
      aria-label="その他"
      title="その他の操作"
      onClick={() => {
        const rect = trigger.current?.getBoundingClientRect();
        if (rect && menu.current) {
          menu.current.style.left = Math.max(8, rect.right - 128) + "px";
          menu.current.style.top = Math.min(rect.bottom + 4, window.innerHeight - 56) + "px";
        }
      }}
      className="rounded border border-[var(--ui-border)] p-1 text-[var(--ui-text-muted)] hover:bg-[var(--ui-surface-subtle)]"
    >
      <Icon name="more" size={14} />
    </button>
    <div
      id={id}
      ref={menu}
      popover="auto"
      className="fixed right-auto bottom-auto m-0 w-32 rounded-[var(--radius-control)] border border-[var(--ui-border)] bg-[var(--ui-surface)] p-1 text-[var(--ui-text)] shadow-[var(--ui-shadow-overlay)]"
    >
      <button
        type="button"
        className="w-full rounded px-2 py-1.5 text-left text-xs text-[var(--ui-text-muted)] hover:bg-[var(--state-error-bg)] hover:text-[var(--state-error-text)]"
        onClick={() => {
          menu.current?.hidePopover();
          onDelete();
        }}
      >
        削除
      </button>
    </div>
  </>;
}

export function DataTable({
  spec,
  profile,
  rows,
  visibleColumns,
  sort,
  onSortChange,
  datasetId,
  isLoading,
  refreshing = false,
  edit = null,
  canEdit = false,
  onStartEdit,
  onChangeCell,
  onSave,
  canSave: _canSave = true,
  onCancelEdit,
  onRequestDelete,
  saving: _saving = false,
  creating = false,
  editReason = null,
  onPickLocation = null,
  onCreateShapeForTrip,
  onCopyTrip,
  onCopyStop,
  selected,
  onToggleSelect,
  onToggleAll,
  emptyMessage,
  onClearSearch,
}: DataTableProps) {
  // 選択できるのは「消せる表 × 権限あり」のときだけ
  const selectable =
    selected !== undefined && spec.editable && canEdit && edit === null;
  const pageKeys = rows.map((row) => row.pk);
  const allSelected =
    selectable &&
    pageKeys.length > 0 &&
    pageKeys.every((pk) => selected.has(pk));
  /**
   * 参照先の spec を引く。
   *
   * 「どの列が GTFS ID でどの列が名前か」はテーブルごとに違う（stops なら
   * `stop_id` / `stop_name`）。**画面に定数で持たない**ため spec から引く。
   * 一覧はキャッシュされるので追加のリクエストにはならない。
   */
  const specs = useTableSpecs(profile);
  const specOf = useCallback(
    (table: string | null): TableSpec | undefined =>
      table
        ? specs.data?.tables.find((item) => item.table === table)
        : undefined,
    [specs.data],
  );

  const columns = spec.columns.filter((column) =>
    visibleColumns.includes(column.name),
  );
  // 操作列は 1 本にまとめる（行編集・複製・削除・地図・専用画面への入口）。
  // 横スクロール中も固定すると、右端のデータ列（agency の URL・メールなど）や
  // 編集中の入力欄に重なるため、固定せず表の最後の列として置く。
  const hasActionColumn =
    spec.editable ||
    spec.has_geometry ||
    spec.table === "trips" ||
    spec.table === "routes" ||
    spec.table === "services";
  // 編集中は上部バナーに保存／取消があるため、行の操作列は隠す。
  // 横に広い表でも入力欄とボタンが画面外へ押し出されないようにする。
  const showActionColumn = hasActionColumn && edit === null;
  // 最初の編集可能な列。編集開始時にここへフォーカスを置く
  const firstEditableIndex = columns.findIndex((column) => column.editable && (creating || !column.key_locked));
  const sortKeys = sort ? sort.split(",") : [];

  const sortStateOf = (name: string): "asc" | "desc" | null => {
    if (sortKeys.includes(name)) return "asc";
    if (sortKeys.includes(`-${name}`)) return "desc";
    return null;
  };

  const handleHeaderClick = (column: ColumnSpec) => {
    // **編集中は並び替えをロックする。** 並びが変わって別の行を編集していた、
    // という事故を防ぐ（UI 設計 6-2）
    if (!column.sortable || edit !== null) return;
    const state = sortStateOf(column.name);
    // 昇順 → 降順 → 解除 の 3 段。解除できないと既定順に戻せない
    if (state === null) onSortChange(column.name);
    else if (state === "asc") onSortChange(`-${column.name}`);
    else onSortChange("");
  };

  const scrollArea = useRef<HTMLDivElement>(null);
  const header = useRef<HTMLTableSectionElement>(null);
  const activePk = edit?.pk;
  useEffect(() => {
    const scroller = scrollArea.current;
    const head = header.current;
    if (!scroller || !head) return;
    const sync = () => { scroller.style.scrollPaddingTop = head.offsetHeight + "px"; };
    sync();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(sync);
    observer.observe(head);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (activePk === undefined) return;
    scrollArea.current?.querySelector("[data-editing-row]")?.scrollIntoView?.({ block: "nearest" });
  }, [activePk]);

  return (
    <div ref={scrollArea} className="table-workspace-scroll relative max-h-[70vh] overflow-auto">
      <table className="data-table w-full border-collapse text-[13px]">
        <thead ref={header} className="sticky top-0 z-10">
          <tr>
            {selectable && (
              <th
                scope="col"
                className="w-8 border-b border-[var(--ui-border)] px-2"
              >
                <input
                  type="checkbox"
                  checked={allSelected}
                  onChange={() => onToggleAll?.(pageKeys)}
                  aria-label="表示中の行をすべて選択"
                />
              </th>
            )}
            {columns.map((column) => {
              const state = sortStateOf(column.name);
              const numeric = isNumericColumn(column);
              const primary =
                column.name === spec.display_column &&
                spec.display_is_name &&
                column.name !== spec.primary_gtfs_id;
              return (
                <th
                  key={column.name}
                  scope="col"
                  onClick={() => handleHeaderClick(column)}
                  onKeyDown={(event) => {
                    if (!column.sortable || edit !== null) return;
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      handleHeaderClick(column);
                    }
                  }}
                  tabIndex={column.sortable ? 0 : undefined}
                  aria-sort={
                    column.sortable
                      ? state === "asc"
                        ? "ascending"
                        : state === "desc"
                          ? "descending"
                          : "none"
                      : undefined
                  }
                  className={`whitespace-nowrap text-left font-semibold ${
                    numeric ? "text-right" : ""
                  } ${column.sortable ? "cursor-pointer hover:bg-[var(--ui-surface-subtle)]" : ""} ${
                    primary ? "primary-col" : ""
                  }`}
                  title={`${column.name}（${column.type} / ${column.requirement}）${
                    column.description ? `\n${column.description}` : ""
                  }`}
                >
                  <span className={`inline-flex items-center gap-1 ${numeric ? "justify-end" : ""}`}>
                    {column.label}
                    {/* 必須区分はサーバの値に従う（プロファイル依存） */}
                    {column.requirement === "必須" && (
                      <span
                        className="text-[var(--state-error-text)]"
                        aria-label="必須"
                      >
                        *
                      </span>
                    )}
                    {column.jp_extension && (
                      <span
                        className="rounded bg-[var(--ui-accent-soft)] px-1 text-[10px] text-[var(--ui-accent)]"
                        title="GTFS-JP 独自の列"
                      >
                        JP
                      </span>
                    )}
                    {state === "asc" && <Icon name="chevronDown" size={12} className="rotate-180" />}
                    {state === "asc" ? null : state === "desc" ? <Icon name="chevronDown" size={12} /> : null}
                  </span>
                </th>
              );
            })}
            {showActionColumn && (
              <th
                scope="col"
                className="action-col w-px whitespace-nowrap text-right font-semibold"
              >
                操作
              </th>
            )}
          </tr>
        </thead>
        <tbody className={isLoading || refreshing ? "opacity-60" : undefined}>
          {/* **新規行は一番上に出す。** 追加したものが見えない位置にあると
              入力できたのか分からない（並び順に紛れるのを避ける） */}
          {creating && edit !== null && (
            <tr data-editing-row className="border-b-2 bg-[var(--ui-row-selected)]">
              {selectable && <td />}
              {columns.map((column, columnIndex) =>
                column.editable ? (
                  <td key={column.name} className="px-1 py-1 align-top">
                    <EditCell
                      rowPk={edit.pk}
                      stopType={edit.values.location_type}
                      column={column}
                      datasetId={datasetId}
                      profile={profile}
                      autoFocus={columnIndex === firstEditableIndex}
                      value={edit.values[column.name] ?? ""}
                      error={
                        edit.errors[column.name] ??
                        edit.serverErrors[column.name]
                      }
                      onChange={(value) => onChangeCell?.(column, value)}
                      onSave={() => onSave?.()}
                      onCancel={() => onCancelEdit?.()}
                    />
                    {/* 必須の列を作成時に明示する（後から 422 で返されるより早い）。
                        **誤りと同じ色にしない** — 赤が 2 種類あると、入力の誤りが
                        どれなのか分からなくなる */}
                    {column.requirement === "必須" &&
                      !edit.errors[column.name] && (
                        <span className="text-xs text-[var(--ui-text-muted)]">
                          必須
                        </span>
                      )}
                    <PickLocationButton
                      column={column}
                      onPick={onPickLocation}
                    />
                  </td>
                ) : (
                  <td
                    key={column.name}
                    className="px-2 py-1 text-xs text-[var(--ui-disabled-text)]"
                  >
                    {/* 作成時に入力できない列（派生値・自動採番） */}—
                  </td>
                ),
              )}
            </tr>
          )}

          {isLoading && rows.length === 0 && (
            <SkeletonRows
              rows={6}
              columns={Math.max(
                columns.length + (selectable ? 1 : 0) + (showActionColumn ? 1 : 0),
                1,
              )}
            />
          )}
          {!isLoading && rows.length === 0 && !creating && (
            <tr>
              <td
                colSpan={Math.max(
                  columns.length + (selectable ? 1 : 0) + (showActionColumn ? 1 : 0),
                  1,
                )}
                className="px-3 py-10 text-center text-[var(--ui-text-muted)]"
              >
                <p>{emptyMessage ?? "行がありません。"}</p>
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
          {rows.map((row) => {
            const mapLink = mapLinkFor(spec, row, datasetId);
            const editing = edit?.pk === row.pk;
            return (
              <tr
                key={row.pk}
                data-editing-row={editing || undefined}
                onDoubleClick={() => {
                  if (editReason === null && edit === null && spec.editable)
                    onStartEdit?.(row);
                }}
                className={`border-b border-[var(--ui-border)] last:border-0 ${
                  editing
                    ? "bg-[var(--ui-row-selected)]"
                    : "hover:bg-[var(--ui-surface-subtle)]"
                }`}
              >
                {selectable && (
                  <td className="px-2">
                    <input
                      type="checkbox"
                      checked={selected.has(row.pk)}
                      onChange={() => onToggleSelect?.(row.pk)}
                      aria-label="この行を選択"
                    />
                  </td>
                )}
                {columns.map((column, columnIndex) =>
                  // **差し替えられない列に入力欄を出さない。** 出すとサーバが
                  // 拒む操作を誘うことになる（`calendar` の運行日 ID）。
                  // 作成時は必要な列なので、既にある行のときだけ塞ぐ
                  editing && column.editable && !column.key_locked ? (
                    <td key={column.name} className="px-1 py-1 align-top">
                      <EditCell
                        rowPk={edit.pk}
                        stopType={edit.values.location_type ?? (typeof row.location_type === "number" ? String(row.location_type) : "")}
                        column={column}
                        datasetId={datasetId}
                        profile={profile}
                        autoFocus={columnIndex === firstEditableIndex}
                        value={edit.values[column.name] ?? ""}
                        valueLabel={referenceLabelOf(
                          column,
                          edit.original ?? row,
                          specOf(column.reference_table),
                        )}
                        error={
                          edit.errors[column.name] ??
                          edit.serverErrors[column.name]
                        }
                        onChange={(value) => onChangeCell?.(column, value)}
                        onSave={() => onSave?.()}
                        onCancel={() => onCancelEdit?.()}
                      />
                      <PickLocationButton
                        column={column}
                        onPick={onPickLocation}
                      />
                    </td>
                  ) : (
                    <td
                      key={column.name}
                      className={`align-top ${
                        isNumericColumn(column) ? "text-right whitespace-nowrap tabular-nums" : ""
                      } ${
                        column.name === spec.display_column &&
                        spec.display_is_name &&
                        column.name !== spec.primary_gtfs_id
                          ? "primary-col"
                          : ""
                      }`}
                    >
                      <div
                        className={`truncate ${
                          /(^|_)(url|website|email)$/.test(column.name)
                            ? "max-w-[7.5rem]"
                            : "max-w-[14rem]"
                        }`}
                        title={cellTitle(
                          column,
                          row,
                          specOf(column.reference_table),
                        )}
                      >
                        <Cell
                          column={column}
                          row={row}
                          spec={spec}
                          datasetId={datasetId}
                          targetSpec={specOf(column.reference_table)}
                        />
                      </div>
                    </td>
                  ),
                )}
                {showActionColumn && (
                  <td className="action-col whitespace-nowrap text-right align-top">
                    <span className="row-actions inline-flex items-center gap-1 whitespace-nowrap">
                        {spec.editable && (
                          <>
                            <button
                              type="button"
                              onClick={() => onStartEdit?.(row)}
                              disabled={editReason !== null || edit !== null}
                              title={
                                editReason ??
                                "この行を編集します（ダブルクリックでも開けます）"
                              }
                              className="rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
                            >
                              編集
                            </button>
                            {(onCopyTrip || onCopyStop) && (
                              <button
                                type="button"
                                className="rounded border border-[var(--ui-border)] px-1.5 py-0.5 text-xs hover:bg-[var(--ui-surface-subtle)]"
                                onClick={() => (onCopyTrip ?? onCopyStop)?.(row)}
                              >
                                複製
                              </button>
                            )}
                            {editReason === null && edit === null && (
                              <RowMenu onDelete={() => onRequestDelete?.(row)} />
                            )}
                          </>
                        )}
                        {/* **停車列の並べ替え・複製は専用画面でしかできない。** 
                            表の行編集は arrival/departure などの単純な列しか
                            直せず、Trip Editor（`/trips/{pk}`）への入口がここに
                            無いと、機能があっても辿り着けない */}
                        {spec.table === "trips" && (
                          <Link
                            to={`/datasets/${datasetId}/trips/${row.pk}`}
                            title="この便を編集する（停車列の並べ替え・複製など）"
                            aria-label="この便を編集する"
                            className="p-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
                          >
                            <Icon name="edit" size={14} />
                          </Link>
                        )}
                        {/* **形状は便に対して割り当てるもの。** 一覧の行から
                            その場で作れないと、Trip Editor を開いてからでないと
                            経路を作れず遠回りになる（要件21）。既にある便は
                            `shape_id` セル自体が Shape Editor へのリンクになる */}
                        {spec.table === "trips" &&
                          !row["shape_id"] &&
                          onCreateShapeForTrip && (
                            <button
                              type="button"
                              onClick={() => onCreateShapeForTrip(row)}
                              disabled={editReason !== null}
                              title={
                                editReason ??
                                "空の形状を作ってこの便に割り当て、停留所を結んだ下書きで形状編集画面を開きます"
                              }
                              aria-label="この便の形状を作成する"
                              className="p-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
                            >
                              <Icon name="map" size={14} />
                            </button>
                          )}
                        {/* **点列はここからしか開かない。** 形状で絞らない
                            `shape_points` の一覧は全形状の点が並ぶだけで意味を持たない */}
                        {spec.table === "shapes" &&
                          typeof row["shape_id"] === "string" && (
                            <Link
                              to={
                                `/datasets/${datasetId}/tables/shape_points` +
                                `?f=shape_id:eq:${encodeURIComponent(row["shape_id"])}`
                              }
                              title="この形状の点を表で見る"
                              aria-label="この形状の点を表で見る"
                              className="p-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
                            >
                              <Icon name="more" size={14} />
                            </Link>
                          )}
                        {/* **曜日パターン・例外日は専用画面でしかできない。**
                            services 自体は service_id しか持たず、Calendar Editor
                            （`/services/{pk}`）への入口がここに無いと、
                            行を作った後どこで曜日を決めればいいか分からない */}
                        {spec.table === "services" && (
                          <Link
                            to={`/datasets/${datasetId}/services/${row.pk}`}
                            title="運行日（曜日パターン・例外日）を編集する"
                            aria-label="運行日を編集する"
                            className="p-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
                          >
                            <Icon name="calendar" size={14} />
                          </Link>
                        )}
                        {/* services は座標を持たないため、地図リンクの対象外
                            （「座標が無い」という警告は意味を持たない） */}
                        {spec.table !== "services" &&
                          (spec.has_geometry ||
                            spec.table === "trips" ||
                            spec.table === "routes") &&
                          (mapLink ? (
                            <Link
                              to={mapLink}
                              title="地図で見る"
                              aria-label="地図で見る"
                              className="p-1 text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
                            >
                              <Icon name="map" size={14} />
                            </Link>
                          ) : spec.table !== "stops" ? (
                            // 座標が無い行。**空欄にせず理由が分かるようにする**
                            <span
                              className="cursor-help text-[var(--state-warning-text)]"
                              title="座標が設定されていないため地図に表示できません"
                            >
                              <Icon name="alertTriangle" size={14} />
                            </span>
                          ) : null)}
                    </span>
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
