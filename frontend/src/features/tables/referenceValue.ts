import type { TableRow, TableSpec } from "../../api/types";

/**
 * 参照の展開形（`{pk, <GTFS ID>, <表示名>}`）から表示を組み立てる。
 *
 * **人が読む名前を主に出す。** `1_01` では停留所が分からない。ただし
 * ID を落とすと編集・照合ができなくなるので、小さく添えて両方見せる。
 *
 * どのキーが ID でどれが名前かは**参照先の spec** が知っている
 * （`primary_gtfs_id` / `display_column`）。キーの並び順に頼らない。
 */
export function referenceParts(
  value: Record<string, unknown>,
  target: TableSpec | undefined,
): { primary: string; secondary: string | null } {
  const idKey = target?.primary_gtfs_id ?? null;
  const nameKey = target?.display_column ?? null;

  const id = idKey && typeof value[idKey] === "string" ? value[idKey] : null;
  const name =
    nameKey && nameKey !== idKey && typeof value[nameKey] === "string"
      ? value[nameKey]
      : null;

  // **名前と ID のどちらを主にするかは参照先が決める。**
  // 停留所は「富山駅前（1_01）」、便は「1平日…101001（富山駅前）」が読みやすい
  if (name && id) {
    return target?.display_is_name === false
      ? { primary: id, secondary: name }
      : { primary: name, secondary: id };
  }
  if (name) return { primary: name, secondary: null };
  if (id) return { primary: id, secondary: null };

  // spec が引けない場合の保険。pk 以外の表示できる値を探す。
  // 文字列（名前・ID）を優先し、数値しか無いときだけ最後に使う。
  let fallbackNumber: string | null = null;
  for (const key of Object.keys(value)) {
    if (key === "pk" || key.startsWith("raw_")) continue;
    const candidate = value[key];
    if (typeof candidate === "string" && candidate) {
      return { primary: candidate, secondary: null };
    }
    if (typeof candidate === "number" && fallbackNumber === null) {
      fallbackNumber = String(candidate);
    }
  }
  if (fallbackNumber !== null) return { primary: fallbackNumber, secondary: null };
  // **内部 pk を画面に出さない。** 参照先の ID も名前も空の行は、
  // `#18` のような利用者に意味の無い番号ではなく未設定であることを示す。
  return { primary: "（名称未設定）", secondary: null };
}

/** 表示名と ID を 1 行にまとめる（選択欄・バナー用）。 */
export function referenceLabel(row: TableRow | Record<string, unknown>, target?: TableSpec): string {
  const { primary, secondary } = referenceParts(row, target);
  return secondary ? `${primary} / ${secondary}` : primary;
}

/**
 * 表の行を利用者向けに 1 語で表す（削除確認・一括削除の失敗表示）。
 *
 * `primary_gtfs_id` が参照の展開形（`calendar.service_id` は
 * `{pk, service_id}`）になっている表がある。オブジェクトをそのまま
 * 文字列扱いすると内部 pk の `#8` に落ちるため、展開形から ID を取り出す。
 */
export function rowLabel(row: TableRow, spec: TableSpec | undefined): string {
  const key = spec?.primary_gtfs_id ?? spec?.display_column;
  const raw = key ? row[key] : undefined;
  if (typeof raw === "string" && raw !== "") return raw;
  if (typeof raw === "number") return String(raw);
  if (raw !== null && typeof raw === "object" && !Array.isArray(raw)) {
    return referenceParts(raw as Record<string, unknown>, undefined).primary;
  }

  const display = spec?.display_column ? row[spec.display_column] : undefined;
  if (typeof display === "string" && display !== "") return display;
  return `#${String(row.pk ?? "")}`;
}
