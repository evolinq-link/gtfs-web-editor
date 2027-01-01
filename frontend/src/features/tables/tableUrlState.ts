/**
 * 表一覧の URL 履歴まわり（検索・フィルター・ページ送り）の純関数。
 *
 * **戻る・進むで URL、入力欄、表示行が一致する**ことを、画面の状態に
 * 依存せずテストできるようにここへ切り出す。
 */

/** URL の `after` の並びをカーソル履歴（古い順）へ戻す。 */
export function cursorStackFromParams(params: URLSearchParams): number[] {
  return params
    .getAll("after")
    .map((value) => Number(value))
    .filter((value) => Number.isFinite(value));
}

/** 次のページへ進む URL を作る（現在の URL は変更しない）。 */
export function appendCursorParam(params: URLSearchParams, cursor: number): URLSearchParams {
  const next = new URLSearchParams(params);
  next.append("after", String(cursor));
  return next;
}

/** 前のページへ戻る URL を作る（最後のカーソルを落とす）。 */
export function popCursorParam(params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params);
  const all = next.getAll("after");
  all.pop();
  next.delete("after");
  for (const value of all) next.append("after", value);
  return next;
}

/**
 * 確定した検索語を URL に反映する。
 * 検索条件が変わったらページは 1 に戻し、カーソル式の続き位置も捨てる。
 */
export function applyKeywordToParams(params: URLSearchParams, keyword: string): URLSearchParams {
  const next = new URLSearchParams(params);
  const trimmed = keyword.trim();
  if (trimmed) next.set("q", trimmed);
  else next.delete("q");
  next.set("page", "1");
  next.delete("after");
  return next;
}
