import { useCallback, useState } from "react";

import type { ColumnSpec, TableRow, TableSpec } from "../../api/types";

/**
 * 行編集の状態と、送信前のクライアント側検証（UI 設計 6-2）。
 *
 * **クライアントで先に型と範囲を検査する。** サーバでも同じ検査をするが
 * （`app/gtfs/field_input.py`）、往復してから「緯度が範囲外」と言われるのは
 * 手戻りが大きい。判断材料（型・範囲・列挙・必須）はすべて spec に載っている。
 *
 * サーバ側の検査を省く意味ではない。**同じ規則を 2 箇所に書いているのではなく、
 * spec という 1 つの定義を両方が参照している。**
 */

export interface EditState {
  pk: number;
  version: number;
  original: TableRow | null;
  initialValues: Record<string, string>;
  /** 列名 → 入力中の文字列。 */
  values: Record<string, string>;
  /** 列名 → エラーメッセージ。 */
  /**
   * 送る前に分かる誤り（形式・桁）。**保存ボタンを止めるのはこれだけ。**
   */
  errors: Record<string, string>;
  /**
   * サーバが返した指摘。
   *
   * **これで保存ボタンを止めない。** 指摘の列に入力欄が無いことがある
   * （表示していない列・派生列）。止めると、利用者は消す手段が無いまま
   * 作成できなくなる（実際にそうなっていた）。送り直せば新しい結果が返る。
   */
  serverErrors: Record<string, string>;
  /**
   * サーバが提案した値（列名 → 値）。**手入力と区別するために持つ。**
   *
   * 提案は条件が変わると差し替わる（停留所で親を選び直すと `stop_id` の
   * 提案も変わる）。そのとき、利用者が自分で打った値を上書きしてはいけない。
   * 「まだ提案のままの欄」だけを差し替えるための記録である。
   */
  suggested?: Record<string, string>;
  /**
   * 利用者が触れた列（入力・消去した列）。
   *
   * 一度でも手を入れた列は、自動提案が再取得されても上書きしない。
   * 「空欄だから提案で埋める」だけだと、利用者が消した必須項目を
   * 提案が勝手に戻してしまい、エラー表示と入力値が食い違う。
   */
  touched: Record<string, boolean>;
  /** 自動提案で値が変わった直後の再検証に使う列定義。 */
  columns: ColumnSpec[];
}

/** 指定した列すべてを検証する。新規行の初期状態と提案適用後に使う。 */
function validateValues(
  columns: ColumnSpec[],
  values: Record<string, string>,
): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const column of columns) {
    const error = validateCell(column, values[column.name] ?? "");
    if (error !== null) errors[column.name] = error;
  }
  return errors;
}

/** 表示用の値を編集用の文字列にする。参照列は pk を入れる。 */
export function toInputValue(column: ColumnSpec, row: TableRow): string {
  if (column.references) {
    const expanded = row[column.name];
    if (expanded && typeof expanded === "object") {
      const pk = (expanded as { pk?: number }).pk;
      return pk === undefined ? "" : String(pk);
    }
    return "";
  }
  const value = row[column.name];
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

export function editableColumns(spec: TableSpec, visible: string[]): ColumnSpec[] {
  return spec.columns.filter((column) => column.editable && visible.includes(column.name));
}

/**
 * GTFS の時刻。**24 時間超を許す**（`25:30:00`）ので上限を設けない（要件11）。
 * 他の画面（Trip Editor の行編集）からも使うため export する。
 */
export const GTFS_TIME_PATTERN = /^\d{1,3}:[0-5]\d(:[0-5]\d)?$/;
const TIME_PATTERN = GTFS_TIME_PATTERN;
const DATE_PATTERN = /^\d{8}$/;

/** 1 セルの検証。エラーが無ければ null。 */
export function validateCell(column: ColumnSpec, raw: string): string | null {
  const value = raw.trim();

  if (value === "") {
    // 必須区分はプロファイル依存なので spec の値に従う（設計書 A-5-5）
    return column.requirement === "必須" ? "必須項目です" : null;
  }

  switch (column.type) {
    case "integer":
    case "enum": {
      if (!/^-?\d+$/.test(value)) return "整数で入力してください";
      const number = Number(value);
      if (column.enum_values.length > 0) {
        const allowed = column.enum_values.map((item) => String(item.value));
        if (!allowed.includes(value)) return `選択肢から選んでください（${allowed.join(" / ")}）`;
      }
      if (column.min_value !== null && number < column.min_value) {
        return `${column.min_value} 以上で入力してください`;
      }
      if (column.max_value !== null && number > column.max_value) {
        return `${column.max_value} 以下で入力してください`;
      }
      return null;
    }
    case "float":
    case "latitude":
    case "longitude":
    case "currency_amount": {
      if (!/^-?\d+(\.\d+)?$/.test(value)) return "数値で入力してください";
      const number = Number(value);
      if (column.min_value !== null && number < column.min_value) {
        return `${column.min_value} 以上で入力してください`;
      }
      if (column.max_value !== null && number > column.max_value) {
        return `${column.max_value} 以下で入力してください`;
      }
      return null;
    }
    case "time":
      // 24 時間超も正当（25:30:00）。上限を設けない（要件11）
      return TIME_PATTERN.test(value) ? null : "HH:MM:SS で入力してください（24 時間超も可）";
    case "date": {
      if (!DATE_PATTERN.test(value)) return "有効な日付を入力してください";
      const iso = [value.slice(0, 4), value.slice(4, 6), value.slice(6)].join("-");
      const date = new Date(iso);
      return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === iso
        && !value.startsWith("0000") ? null : "有効な日付を入力してください";
    }
    case "color":
      return /^#?[0-9a-fA-F]{6}$/.test(value) ? null : "6 桁の 16 進数で入力してください";
    case "foreign_id":
      return /^\d+$/.test(value) ? null : "参照先の内部 pk を指定してください";
    default:
      if (column.max_length !== null && value.length > column.max_length) {
        return `${column.max_length} 文字以内で入力してください`;
      }
      return null;
  }
}

/** 変更された列だけを API の payload へ。参照列は `<列名>_pk` で送る。 */
export function buildPayload(
  columns: ColumnSpec[],
  edit: EditState,
  original: TableRow,
): Record<string, unknown> {
  const payload: Record<string, unknown> = {};

  for (const column of columns) {
    const next = edit.values[column.name];
    if (next === undefined) continue;
    const before = toInputValue(column, original);
    if (next.trim() === before.trim()) continue;

    const trimmed = next.trim();
    // 参照は展開形では更新できない。`<列名>_pk` で送る（API 設計 6-1）
    const key = column.references ? `${column.name}_pk` : column.name;

    if (trimmed === "") {
      payload[key] = null;
      continue;
    }

    switch (column.type) {
      case "integer":
      case "enum":
      case "foreign_id":
      case "float":
      case "latitude":
      case "longitude":
      case "currency_amount":
        payload[key] = Number(trimmed);
        break;
      default:
        payload[key] = trimmed;
    }
  }

  return payload;
}

/** 新規行を表す `pk`。**実在する pk と衝突しない値**を使う。 */
export const NEW_ROW_PK = -1;

export function isNewRow(edit: EditState | null): boolean {
  return edit !== null && edit.pk === NEW_ROW_PK;
}

/**
 * 新規作成の payload。
 *
 * 更新と違って「変更された列だけ」ではなく、**入力された列すべて**を送る。
 * 既定値のある列（`pickup_type` など）を送らないと、サーバ側の必須判定と
 * 食い違うことがあるためである。
 */
export function buildCreatePayload(
  columns: ColumnSpec[],
  edit: EditState,
): Record<string, unknown> {
  const empty: TableRow = { pk: NEW_ROW_PK };
  return buildPayload(columns, edit, empty);
}

export function hasDraftChanges(edit: EditState | null): boolean {
  return edit !== null && (isNewRow(edit) || Object.entries(edit.values).some(
    ([name, value]) => value.trim() !== (edit.initialValues[name] ?? "").trim(),
  ));
}

export function useRowEditing() {
  const [edit, setEdit] = useState<EditState | null>(null);

  /**
   * 空の行で編集を始める（新規作成）。
   *
   * spec が初期値を持つ列だけ埋める（`agency_timezone` → `Asia/Tokyo`）。
   * **列挙には既定値を置かない。** `0` が意味を持つ列があり、選ばせるべきである。
   */
  const startNew = (columns: ColumnSpec[], source?: TableRow) => {
    const values: Record<string, string> = {};
    for (const column of columns) {
      values[column.name] = source ? toInputValue(column, source) : (column.default_value ?? "");
    }
    setEdit({
      pk: NEW_ROW_PK,
      version: 0,
      original: null,
      initialValues: values,
      values,
      // **空の必須項目も最初から誤りとして扱う。** 作成ボタンを有効にすると、
      // 押してからサーバに断られるまで理由が分からず、必須の選択肢を
      // 選んでいない行まで作成できてしまう。
      errors: validateValues(columns, values),
      serverErrors: {},
      touched: {},
      columns,
    });
  };

  const start = (row: TableRow, columns: ColumnSpec[]) => {
    const values: Record<string, string> = {};
    for (const column of columns) {
      values[column.name] = toInputValue(column, row);
    }
    setEdit({
      pk: row.pk,
      version: row.version ?? 0,
      original: row,
      initialValues: values,
      values,
      errors: {},
      serverErrors: {},
      touched: {},
      columns,
    });
  };

  const change = (column: ColumnSpec, value: string) => {
    setEdit((previous) => {
      if (previous === null) return previous;
      const error = validateCell(column, value);
      const errors = { ...previous.errors };
      if (error === null) delete errors[column.name];
      else errors[column.name] = error;

      // 値が変わったらサーバの指摘は古い。消す（直したのに赤いままにしない）
      const serverErrors = { ...previous.serverErrors };
      delete serverErrors[column.name];

      return {
        ...previous,
        values: { ...previous.values, [column.name]: value },
        errors,
        serverErrors,
        // 一度でも触った列は、あとから届いた提案で上書きしない。
        // とくに空欄に戻した必須項目を提案が復活させるのを防ぐ。
        touched: { ...previous.touched, [column.name]: true },
      };
    });
  };

  const setServerErrors = (serverErrors: Record<string, string>) => {
    setEdit((previous) => (previous === null ? previous : { ...previous, serverErrors }));
  };

  /**
   * サーバの提案（次の ID など）を空欄に置く。
   *
   * **手で入れた値は上書きしない。** 空欄か、前回の提案のままの欄だけを
   * 差し替える。停留所で親を選び直すと提案が変わるため、そのときに
   * 利用者の入力を消さないことが要点である。
   */
  const applySuggestion = useCallback((next: Record<string, string>) => {
    setEdit((previous) => {
      if (previous === null) return previous;
      const before = previous.suggested ?? {};
      const touched = previous.touched;
      const columns = new Map(
        previous.columns.map((column) => [column.name, column]),
      );
      const values = { ...previous.values };
      const errors = { ...previous.errors };
      const serverErrors = { ...previous.serverErrors };
      let changed = false;

      for (const [name, value] of Object.entries(next)) {
        // **手入力・クリアした列は提案で戻さない。**
        if (touched[name]) continue;
        const current = values[name] ?? "";
        if (current !== "" && current !== before[name]) continue;
        if (current === value) continue;
        values[name] = value;
        changed = true;

        // 提案で必須エラーが解消されたら、その場で表示も更新する
        const column = columns.get(name);
        if (column) {
          const error = validateCell(column, value);
          if (error === null) delete errors[name];
          else errors[name] = error;
        }
        delete serverErrors[name];
      }

      // 同じ提案が再度届いただけなら再描画しない（無限ループを作らない）
      if (!changed && JSON.stringify(before) === JSON.stringify(next)) return previous;
      return {
        ...previous,
        values,
        errors,
        serverErrors,
        suggested: next,
        touched,
      };
    });
  }, []);

  // 参照を安定させる（Esc の購読を毎レンダー貼り直さないため）
  const cancel = useCallback(() => setEdit(null), []);

  return { edit, start, startNew, change, cancel, setServerErrors, applySuggestion };
}
