import { ConfirmDialog } from "../../components/ConfirmDialog";

/**
 * 同じ表記が複数あるときに、まとめて設定するかを尋ねる（要件23 / UI 設計 10章）。
 *
 * **同じ名前の停留所は実データに普通にある**（同一停留所の複数の標柱、別ルートの
 * 同名停留所）。1 つ読みを入れるたびに同じ文字を打たせない。
 *
 * ただし**黙ってまとめない。** 「本町」をほんちょう / ほんまちと読み分ける例が
 * あり、まとめると読み分けができなくなる。だから確定時に尋ねる。
 */
export interface SameValueInfo {
  value: string | null;
  count: number;
  records: { record_pk: number; record_id: string }[];
  /** その行だけの読み（record_id 方式）が既にある数。 */
  record_reading_count: number;
}

export function BulkReadingDialog({
  info,
  text,
  busy,
  onBulk,
  onSingle,
  onCancel,
}: {
  info: SameValueInfo;
  text: string;
  busy: boolean;
  onBulk: () => void;
  onSingle: () => void;
  onCancel: () => void;
}) {
  const others = info.count - 1;

  return (
    <ConfirmDialog
      open
      title={`同じ名称が ${info.count} 件あります`}
      confirmLabel={`まとめて設定（${info.count} 件）`}
      cancelLabel="この 1 件だけ"
      busy={busy}
      onConfirm={onBulk}
      // **「キャンセル」を単独設定に割り当てる。** 打った読みを捨てさせない
      // （確定操作の直後なので、何も起きずに閉じるのは取り消しに見える）
      onCancel={onSingle}
    >
      <p className="text-sm">
        <strong>{info.value}</strong> は他に {others} 件あります。読み <strong>{text}</strong>{" "}
        を同じ名称すべてに設定できます。
      </p>
      <p className="mt-2 text-xs text-[var(--ui-text-muted)]">
        まとめて設定すると、<code>translations.txt</code> に<strong>名称に対する 1 行</strong>
        として保存します（後から増えた同名の行にも 効きます）。あとで 1
        件だけ違う読みにしたくなったら、その行を個別に設定すれば そちらが優先されます。
      </p>
      {info.record_reading_count > 0 && (
        <p className="mt-2 text-xs text-[var(--state-warning-text)]">
          このうち {info.record_reading_count} 件は個別に設定済みです。個別の設定が優先される
          ため、その {info.record_reading_count} 件は変わりません。
        </p>
      )}
      {info.records.length > 0 && (
        <p className="mt-2 text-xs text-[var(--ui-text-muted)]">
          対象: {info.records.map((item) => item.record_id).join("、")}
        </p>
      )}
      <button
        type="button"
        onClick={onCancel}
        disabled={busy}
        className="mt-3 text-xs text-[var(--ui-text-muted)] underline hover:no-underline dark:text-[var(--ui-disabled-text)]"
      >
        保存せずに閉じる
      </button>
    </ConfirmDialog>
  );
}
