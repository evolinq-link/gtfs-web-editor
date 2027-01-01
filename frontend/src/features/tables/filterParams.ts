import type { FilterEntry } from "./useTableData";

/**
 * `?f=<列>:<演算子>:<値>` を絞り込みへ変換する（API 設計 1-6 と同じ組み）。
 *
 * **値に `:` が入りうる**（時刻の `25:30:00`）ので、区切りは先頭 2 つだけを見る。
 * 列名・演算子の妥当性はここで判定しない — 不正なら一覧 API が 422 を返し、
 * その理由が画面に出る（ここで黙って捨てると絞り込めない理由が分からない）。
 */
export function parseFilterParams(joined: string): FilterEntry[] {
  const entries: FilterEntry[] = [];
  for (const item of joined.split("|")) {
    if (!item) continue;
    const first = item.indexOf(":");
    if (first <= 0) continue;
    const second = item.indexOf(":", first + 1);
    if (second < 0) continue;
    const rawValue = item.slice(second + 1);
    let value = rawValue;
    try {
      value = decodeURIComponent(rawValue);
    } catch {
      // 既存の URL に生の % が含まれていても壊さない
    }
    entries.push({
      column: item.slice(0, first),
      op: item.slice(first + 1, second),
      value,
    });
  }
  return entries;
}

/**
 * 絞り込みを URL の `f` に書き戻した新しいクエリを返す（他のクエリは保つ）。
 *
 * **絞り込みは URL を正とする。** 画面の state だけで持つと、別の画面から
 * 「戻る」で帰ったときに消える。列が未選択の行（作りかけ）は書かない。
 */
export function withFilterParams(
  current: URLSearchParams,
  filters: FilterEntry[],
): URLSearchParams {
  const params = new URLSearchParams(current);
  params.delete("f");
  for (const entry of filters) {
    if (entry.column) {
      // `|` は複数フィルタの区切りなので、値の中の `|` と衝突しないよう包む
      params.append(
        "f",
        `${entry.column}:${entry.op}:${encodeURIComponent(entry.value)}`,
      );
    }
  }
  return params;
}
