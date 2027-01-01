/**
 * その画面の「保存のタイミング」を伝える表示。
 *
 * **画面ごとに保存の作法が違うことを隠さない。** この製品には 3 種類ある。
 *
 *   draft   … 下書きに溜め、「保存」で一括（地図の位置・形状の点列）
 *   row     … 行ごとに保存（表の行編集・停車時刻）
 *   cell    … 入力ごとに保存（読み仮名）
 *
 * それぞれ理由があるが（下書きは 1 点ずつ確認させないため、行は列どうしの
 * 整合を壊さないため、セルは数百件の入力を離脱で失わないため）、
 * **利用者はその理由を知らない。** 同じ言い方で明示すれば、どの画面でも
 * 「いつ書き込まれるか」を読み取れる。文言を 1 箇所に置くのはそのためである。
 */

export type SaveMode = "draft" | "row" | "cell";

const TEXT: Record<SaveMode, { headline: string; keys: string }> = {
  draft: {
    headline: "保存するまでサーバへ書き込みません",
    keys: "Ctrl+Z で取り消し / 「保存」でまとめて書き込み",
  },
  row: {
    headline: "行ごとに保存します",
    keys: "Enter で保存 / Esc で取消",
  },
  cell: {
    headline: "入力ごとに保存します",
    keys: "Enter で保存して次へ / Esc で取り消し",
  },
};

export function SaveModeNotice({
  mode,
  extra,
  creating = false,
}: {
  mode: SaveMode;
  /** 画面固有の補足（1 文まで）。 */
  extra?: string;
  creating?: boolean;
}) {
  const text = mode === "row" && creating
    ? { headline: "作成するまでサーバへ書き込みません", keys: "Enter で作成 / Esc で取消" }
    : TEXT[mode];
  return (
    <p className="text-sm text-slate-700 dark:text-slate-300">
      <strong className="text-slate-700 dark:text-slate-300">{text.headline}</strong>
      <span className="mx-1">·</span>
      {text.keys}
      {extra ? `。${extra}` : ""}
    </p>
  );
}
