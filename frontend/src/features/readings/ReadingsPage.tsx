import { useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import { ApiError } from "../../api/client";
import { Icon } from "../../components/Icon";
import { SaveModeNotice } from "../../components/SaveModeNotice";
import { SkeletonRows } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { useImeGuard } from "../../lib/imeEnter";
import { useDatasetSummary } from "../datasets/useDatasets";
import {
  READING_LANGUAGE,
  useFocusRow,
  useMissingReadings,
  useReadingTargets,
  useReadings,
  useSameValue,
  useUpsertReading,
} from "./useReadings";
import type { SameValueResponse } from "./useReadings";
import { BulkReadingDialog } from "./BulkReadingDialog";
import { useRunValidation } from "../validation/useValidation";
import type { MissingReading, ReadingItem, ReadingTarget } from "./useReadings";

/**
 * S-11 読み仮名・翻訳（UI 設計 12章）。
 *
 * **GTFS-JP 一級対応で最も作業量が多い画面。** 実フィードで 1,500 件規模の
 * 欠落が出るため、次の 3 点を満たす形にしてある。
 *
 *   1. **セル単位の即時保存**（UI 設計 1-4 の例外）。数百件を一括保存に
 *      すると、途中で離脱したときに全部消える
 *   2. **Enter で下の行へ**。1 件ごとにマウスへ持ち替えない
 *   3. **`via` を表示する。** `record_id` 方式と `field_value` 方式が併存
 *      すると前者が優先されるため、「入力したのに反映されない」の原因が
 *      分かるようにする（設計書 A-5-4）
 */

type SaveState = "idle" | "saving" | "saved" | "error";

interface RowKey {
  table: string;
  field: string;
  recordPk: number;
}

function keyOf(row: RowKey): string {
  return `${row.table}.${row.field}.${row.recordPk}`;
}

interface EditableRow extends RowKey {
  recordId: string;
  value: string | null;
  severity: "ERROR" | "WARNING" | null;
  current: string;
  via: string | null;
}

export function ReadingsPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);
  const summary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canEdit = summary.data?.dataset.permissions.edit_gtfs ?? false;
  const toast = useToast();

  /**
   * 表の「読み未設定」から飛んで来たときの目印（要件42 の「問題から入る」導線）。
   *
   * **その行にたどり着けなければ意味がない。** テーブルで絞り込み、該当行へ
   * スクロールして入力欄にフォーカスする。
   */
  const [searchParams] = useSearchParams();
  const focusTable = searchParams.get("table") ?? "";
  const focusField = searchParams.get("field") ?? "";
  const focusRecord = searchParams.get("record");
  const focusKey =
    focusTable && focusField && focusRecord ? `${focusTable}.${focusField}.${focusRecord}` : null;

  const [language, setLanguage] = useState(searchParams.get("lang") || READING_LANGUAGE);
  const [missingOnly, setMissingOnly] = useState(searchParams.get("missing") !== "false");
  const [table, setTable] = useState<string>(focusTable);
  // 「⚪️の翻訳をつくる」で対象（テーブル×列）を選んだときだけ入る。
  // テーブルに複数の対象列があるときに混ざらないようにする（例: routes の
  // route_long_name と route_desc）。
  const [field, setField] = useState<string>(focusField);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [states, setStates] = useState<Record<string, SaveState>>({});
  const inputs = useRef<Record<string, HTMLInputElement | null>>({});
  // 変換確定の Enter で保存・行送りをしない（lib/imeEnter.ts）
  const ime = useImeGuard();

  // 件数（missing_count）は現在の言語ぶんだけ取る（「対象を選んで始める」パネル用）
  const targets = useReadingTargets(datasetId, language);
  const missing = useMissingReadings(datasetId, {
    language,
    tables: table || undefined,
    field: field || undefined,
  });

  /** テーブル選択・対象選択どちらから来ても、直後にこの対象を作業対象にする。 */
  const startTarget = (target: { table: string; field: string }) => {
    setTable(target.table);
    setField(target.field);
    setMissingOnly(true);
  };

  // 「未設定のみ」を外したときは、対象を 1 つ選んで設定済みも表示する
  const firstTarget = targets.data?.targets[0];
  const listTable = table || firstTarget?.table || "stops";
  const listField =
    field ||
    targets.data?.targets.find((item) => item.table === listTable)?.field ||
    "stop_name";
  const all = useReadings(datasetId, {
    table: listTable,
    field: listField,
    languages: [language],
    enabled: !missingOnly,
  });

  /**
   * 一覧の「読み込み中…」。
   *
   * **無効にしたクエリを読み込み中と数えない。** TanStack Query は
   * `enabled: false` の query を `status: "pending"` のままにするため、
   * `isPending` で判定すると「未設定のみ」を入れているあいだ `all` が
   * ずっと pending で、**残り 0 件でも一覧が永久に「読み込み中…」**になる。
   * `isLoading`（= pending かつ通信中）は無効な query で false になる。
   */
  const loading = missing.isLoading || all.isLoading;

  const upsert = useUpsertReading(datasetId);
  const sameValue = useSameValue(datasetId);

  /**
   * 一括設定の問いかけ。
   *
   * **確定してから尋ねる。** 打ち終わる前に「まとめますか」と聞くと、入力の
   * 邪魔になる。打った読みは `pending` に持っておき、どちらを選んでも捨てない。
   */
  const [pending, setPending] = useState<{
    row: { table: string; field: string; recordPk: number };
    text: string;
    info: SameValueResponse;
    /** 一覧の行に結果を返すための後始末（どちらを選んでも必ず呼ぶ）。 */
    settle?: ((state: SaveState) => void) | undefined;
  } | null>(null);

  /**
   * 読みを保存する。`method` が `field_value` なら同じ名称すべてに効く。
   *
   * **同じ表記が複数あるときは、確定時に尋ねてから決める**（同名別読みを
   * 潰さないため / 「本町」をほんちょう・ほんまちと読み分ける例がある）。
   */
  const applyReading = (
    row: { table: string; field: string; recordPk: number },
    text: string,
    method: "record_id" | "field_value",
    onDone?: () => void,
  ) => {
    upsert.mutate(
      {
        table: row.table,
        field: row.field,
        record_pk: row.recordPk,
        language,
        text,
        method,
      },
      {
        onSuccess: () => {
          toast.showSuccess(
            method === "field_value" ? "同じ名称すべてに設定しました" : "読み仮名を保存しました",
            text,
          );
          onDone?.();
        },
        onError: (error) => {
          toast.showError(error);
          onDone?.();
        },
      },
    );
  };

  /** 確定。同じ表記が 2 件以上あれば尋ね、1 件ならそのまま保存する。 */
  const confirmReading = (
    row: { table: string; field: string; recordPk: number },
    text: string,
    onSettled?: (state: SaveState) => void,
  ) => {
    sameValue.mutate(
      { table: row.table, field: row.field, recordPk: row.recordPk, language },
      {
        onSuccess: (info) => {
          if (info.count > 1) {
            // **まだ保存していない。** 行の状態は問いかけの答えが出てから返す
            // （ここで「保存しました」にすると、閉じただけで保存済みに見える）
            setPending({ row, text, info, settle: onSettled });
            return;
          }
          applyReading(row, text, "record_id", () => onSettled?.("saved"));
        },
        // **件数が分からなくても保存はできる。** 問いかけのための情報であり、
        // ここで失敗しても入力を捨てない（1 件として保存する）
        onError: () => applyReading(row, text, "record_id", () => onSettled?.("saved")),
      },
    );
  };
  const revalidate = useRunValidation(datasetId);

  /**
   * 表から指定された 1 行を**直接引く**。
   *
   * 未設定の一覧は上限（500 件）があり、数千件あるフィードでは指定された行が
   * 一覧に載らない。**一覧に無いから直せない**のは行き止まりなので、単行取得で
   * 値と読み仮名を持ってきて専用の入力欄を出す。
   */
  const focusRow = useFocusRow(datasetId, focusTable, focusField, focusRecord, language);

  const rows: EditableRow[] = useMemo(() => {
    if (missingOnly) {
      return (missing.data?.items ?? []).map((item: MissingReading) => ({
        table: item.table,
        field: item.field,
        recordPk: item.record_pk,
        recordId: item.record_id,
        value: item.value,
        severity: item.severity,
        current: "",
        via: null,
      }));
    }

    return (all.data?.items ?? []).map((item: ReadingItem) => {
      const reading = item.translations[language];
      return {
        table: item.table,
        field: item.field,
        recordPk: item.record_pk,
        recordId: item.record_id,
        value: item.value,
        severity: null,
        current: reading?.text ?? "",
        via: reading?.via ?? null,
      };
    });
  }, [missingOnly, missing.data, all.data, language]);

  const save = (row: EditableRow, text: string) => {
    const key = keyOf(row);
    const trimmed = text.trim();
    if (!trimmed || trimmed === row.current) return;

    setStates((previous) => ({ ...previous, [key]: "saving" }));
    confirmReading(
      { table: row.table, field: row.field, recordPk: row.recordPk },
      trimmed,
      (state) => setStates((previous) => ({ ...previous, [key]: state })),
    );
  };

  /** 指定された行の入力欄。開いた直後にここへフォーカスする。 */
  const focusInput = useRef<HTMLInputElement | null>(null);
  const focused = useRef(false);

  useEffect(() => {
    if (focused.current) return;
    // 専用の入力欄があればそこへ。無ければ一覧の該当行へ
    const input = focusInput.current ?? (focusKey === null ? null : inputs.current[focusKey]);
    if (!input) return;
    focused.current = true;
    input.scrollIntoView({ block: "center", behavior: "smooth" });
    input.focus();
    input.select();
  }, [focusKey, rows, focusRow.row]);

  const saveFocusRow = (text: string) => {
    const target = focusRow.row;
    const trimmed = text.trim();
    if (target === null || !trimmed || trimmed === target.current) return;

    confirmReading(
      { table: target.table, field: target.field, recordPk: target.recordPk },
      trimmed,
    );
  };

  const focusNext = (index: number) => {
    const next = rows[index + 1];
    if (!next) return;
    inputs.current[keyOf(next)]?.focus();
  };

  const errorCount = missing.data?.by_severity["ERROR"] ?? 0;
  const warningCount = missing.data?.by_severity["WARNING"] ?? 0;
  const done = missingOnly && (missing.data?.total ?? 0) === 0;

  return (
    <div className="space-y-3">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">読み仮名・翻訳</h1>
        <span className="text-sm">
          残り{" "}
          <span className="inline-flex items-center gap-0.5 text-[var(--state-error-text)]">
            <Icon name="alertCircle" size={14} />
            {errorCount}
          </span>{" "}
          <span className="inline-flex items-center gap-0.5 text-[var(--state-warning-text)]">
            <Icon name="alertTriangle" size={14} />
            {warningCount}
          </span>
        </span>
        <button
          type="button"
          disabled={!canEdit || revalidate.isPending}
          onClick={() =>
            revalidate.mutate(undefined, {
              onSuccess: () => toast.showSuccess("再検証を開始しました"),
              onError: (error) => toast.showError(error),
            })
          }
          className="ml-auto rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
          title="読み仮名を埋め終わったら再検証して残り作業を確認します"
        >
          {revalidate.isPending ? "再検証中…" : "再検証する"}
        </button>
      </header>

      {done && (
        <p className="rounded border border-[var(--state-success-border)] bg-[var(--state-success-bg)] px-3 py-2 text-sm text-[var(--state-success-text)]">
          この言語の未設定はありません。再検証して結果を確認してください。
        </p>
      )}

      {/* --- 対象を選んで始める --------------------------------------------
          「⚪️の翻訳をつくる」の入口。対象ごとの残り件数を見せ、選ぶだけで
          その対象の未設定一覧に絞り込む（テーブル選択の手間・列の混在を無くす）。 */}
      <TargetPicker
        targets={targets.data?.targets ?? []}
        language={language}
        active={{ table, field }}
        onSelect={startTarget}
      />

      {/* --- 絞り込み ----------------------------------------------------- */}
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={missingOnly}
            onChange={(event) => setMissingOnly(event.target.checked)}
          />
          未設定のみ
        </label>

        <label className="flex items-center gap-1">
          テーブル
          <select
            value={table}
            onChange={(event) => {
              // **手動でテーブルを選び直したら列の絞り込みは外す。** 対象パネルで
              // 選んだ列のまま残ると、別テーブルを選んだのに一覧が空に見える。
              setTable(event.target.value);
              setField("");
            }}
            className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-0.5 bg-[var(--ui-surface)]"
          >
            <option value="">全て</option>
            {[...new Set((targets.data?.targets ?? []).map((item) => item.table))].map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>

        <label className="flex items-center gap-1">
          言語
          <select
            value={language}
            onChange={(event) => setLanguage(event.target.value)}
            className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-0.5 bg-[var(--ui-surface)]"
          >
            <option value="ja-Hrkt">ja-Hrkt（読み仮名）</option>
            <option value="en">en（英訳）</option>
            <option value="ja">ja</option>
          </select>
        </label>

        {missing.data?.truncated && (
          <span className="text-xs text-[var(--state-warning-text)]">
            全 {missing.data.total.toLocaleString()} 件のうち {missing.data.returned} 件を
            表示しています（保存すると次が出ます）。
          </span>
        )}
      </div>

      {!canEdit && (
        <p className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-xs text-[var(--ui-text)] bg-[var(--ui-surface)]">
          編集権限がないため閲覧のみです。
        </p>
      )}

      {/* --- 表から指定された行（要件42 の「問題から入る」導線）------------- */}
      {focusRow.row !== null && (
        <section className="rounded border border-[var(--state-info-border)] bg-[var(--state-info-bg)] p-3">
          <h2 className="text-xs font-semibold text-[var(--ui-accent)]">
            表から指定された行
          </h2>
          <div className="mt-1 flex flex-wrap items-end gap-3 text-sm">
            <span>
              <span className="text-xs text-[var(--ui-text-muted)]">
                {focusRow.row.table} / {focusRow.row.field}
              </span>
              <span className="block font-medium">{focusRow.row.value}</span>
              <span className="text-xs text-[var(--ui-text-muted)]">
                {focusRow.row.recordId}
              </span>
            </span>
            <label className="text-xs">
              {language}
              <input
                ref={(element) => {
                  focusInput.current = element;
                }}
                type="text"
                defaultValue={focusRow.row.current}
                disabled={!canEdit}
                onCompositionEnd={ime.onCompositionEnd}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && ime.isCommitKey(event)) {
                    event.preventDefault();
                    saveFocusRow(event.currentTarget.value);
                  }
                }}
                onBlur={(event) => saveFocusRow(event.target.value)}
                placeholder={language === "ja-Hrkt" ? "ひらがな・カタカナ" : ""}
                className="mt-0.5 block w-64 rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
              />
            </label>
            {focusRow.row.current && (
              <span className="text-xs text-[var(--state-success-text)]">
                設定済み（上書きできます）
              </span>
            )}
          </div>
        </section>
      )}

      {/* --- 一括設定の問いかけ ------------------------------------------- */}
      {pending && (
        <BulkReadingDialog
          info={pending.info}
          text={pending.text}
          busy={upsert.isPending}
          onBulk={() =>
            applyReading(pending.row, pending.text, "field_value", () => {
              pending.settle?.("saved");
              setPending(null);
            })
          }
          onSingle={() =>
            applyReading(pending.row, pending.text, "record_id", () => {
              pending.settle?.("saved");
              setPending(null);
            })
          }
          onCancel={() => {
            // 保存しない。行の印も戻す（打った文字は入力欄に残る）
            pending.settle?.("idle");
            setPending(null);
          }}
        />
      )}

      {/* --- 一覧 --------------------------------------------------------- */}
      <div className="overflow-x-auto rounded border border-[var(--ui-border)]">
        <table className="w-full text-sm">
          <thead className="bg-[var(--ui-surface-subtle)] text-left bg-[var(--ui-surface)]">
            <tr>
              <th className="w-8 px-2 py-1.5" />
              <th className="px-2 py-1.5">テーブル</th>
              <th className="px-2 py-1.5">ID</th>
              <th className="px-2 py-1.5">元の値</th>
              <th className="px-2 py-1.5">{language}</th>
              <th className="w-16 px-2 py-1.5" />
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 &&
              (loading ? (
                <SkeletonRows rows={6} columns={6} />
              ) : (
                <tr>
                  <td colSpan={6} className="px-2 py-6 text-center text-[var(--ui-text-muted)]">
                    {missingOnly
                      ? // **次にできることを書く。** 未設定が無いのは正常な状態であり、
                        // 「対象がありません」だけでは行き止まりに見える
                        "未設定はありません。「未設定のみ」を外すと、設定済みの読み仮名も一覧できます。"
                      : "対象がありません。"}
                  </td>
                </tr>
              ))}
            {rows.map((row, index) => {
              const key = keyOf(row);
              const highlighted = key === focusKey;
              const state = states[key] ?? "idle";
              return (
                <tr
                  key={key}
                  className={`border-t border-[var(--ui-border)] ${
                    // 飛んで来た行を目立たせる（どれを直せばよいか分かるように）
                    highlighted ? "bg-[var(--ui-accent-soft)]" : ""
                  }`}
                >
                  <td className="px-2 py-1 text-center">
                    {row.severity === "ERROR" && (
                      <span className="inline-flex text-[var(--state-error-text)]" title="必須">
                        <Icon name="alertCircle" size={14} />
                      </span>
                    )}
                    {row.severity === "WARNING" && (
                      <span className="inline-flex text-[var(--state-warning-text)]" title="推奨">
                        <Icon name="alertTriangle" size={14} />
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-1 text-xs text-[var(--ui-text-muted)]">
                    {row.table}
                    <span className="ml-1 text-[var(--ui-disabled-text)]">{row.field}</span>
                  </td>
                  <td className="px-2 py-1 font-mono text-xs">{row.recordId}</td>
                  <td className="max-w-[16rem] truncate px-2 py-1">{row.value}</td>
                  <td className="px-2 py-1">
                    <input
                      ref={(element) => {
                        inputs.current[key] = element;
                      }}
                      defaultValue={row.current}
                      disabled={!canEdit}
                      onChange={(event) =>
                        setDrafts((previous) => ({ ...previous, [key]: event.target.value }))
                      }
                      onBlur={(event) => save(row, event.target.value)}
                      onCompositionEnd={ime.onCompositionEnd}
                      onKeyDown={(event) => {
                        // 変換確定の Enter は「保存して次の行へ」にしない
                        if (event.key === "Enter" && ime.isCommitKey(event)) {
                          event.preventDefault();
                          save(row, event.currentTarget.value);
                          focusNext(index);
                        }
                        if (event.key === "Escape") {
                          event.currentTarget.value = row.current;
                          setDrafts((previous) => {
                            const next = { ...previous };
                            delete next[key];
                            return next;
                          });
                        }
                      }}
                      placeholder={language === "ja-Hrkt" ? "ひらがな・カタカナ" : ""}
                      className="w-full rounded border border-[var(--ui-border)] px-1 py-0.5 disabled:bg-[var(--ui-surface-subtle)] bg-[var(--ui-surface)]"
                    />
                    {/* **どちらの方式で解決されたかを見せる**（設計書 A-5-4） */}
                    {row.via === "field_value" && (
                      <span
                        className="text-[10px] text-[var(--ui-text-muted)]"
                        title="同じ表記すべてに適用される指定（field_value 方式）です。この行だけ変えると record_id 方式の行が作られ、そちらが優先されます"
                      >
                        同名一括（field_value）
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-1 text-center text-xs">
                    {state === "saving" && (
                      <span className="inline-block h-2 w-2 rounded-full bg-[var(--ui-text-muted)]" />
                    )}
                    {state === "saved" && (
                      <span className="inline-flex text-[var(--state-success-text)]">
                        <Icon name="check" size={14} />
                      </span>
                    )}
                    {state === "error" && (
                      <span className="inline-flex text-[var(--state-error-text)]">
                        <Icon name="alertCircle" size={14} />
                      </span>
                    )}
                    {state === "idle" && drafts[key] !== undefined && (
                      <span className="text-[var(--ui-disabled-text)]">…</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="space-y-1">
        <SaveModeNotice
          mode="cell"
          extra="入力欄から離れても保存します（IME の変換確定では保存しません）"
        />
        <p className="flex flex-wrap items-center gap-3 text-xs text-[var(--ui-text-muted)]">
          <span className="inline-flex items-center gap-1">
            <Icon name="check" size={12} />
            保存済み
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-2 w-2 rounded-full bg-[var(--ui-text-muted)]" />
            保存中
          </span>
          <span className="inline-flex items-center gap-1">
            <Icon name="alertCircle" size={12} />
            保存失敗
          </span>
        </p>
      </div>

      {missing.isError && (
        <p className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-3 py-2 text-sm text-[var(--state-error-text)]">
          {ApiError.is(missing.error)
            ? describeError(missing.error).message
            : "一覧を読み込めませんでした。"}
        </p>
      )}
    </div>
  );
}

/**
 * 「⚪️の翻訳をつくる」入口。
 *
 * 対象（テーブル×列）ごとに残り件数を見せ、選ぶだけでその対象だけの未設定
 * 一覧に絞り込める。テーブル名だけの選択だと同じテーブルの複数列（例:
 * routes の route_long_name と route_desc）が混ざるため、列まで指定する。
 */
function TargetPicker({
  targets,
  language,
  active,
  onSelect,
}: {
  targets: ReadingTarget[];
  language: string;
  active: { table: string; field: string };
  onSelect: (target: { table: string; field: string }) => void;
}) {
  if (targets.length === 0) return null;

  const verb = language === "ja-Hrkt" ? "読み仮名をつくる" : "翻訳をつくる";

  return (
    <div className="flex flex-wrap gap-2">
      {targets.map((target) => {
        const count = target.missing_count;
        const isActive = active.table === target.table && active.field === target.field;
        const isDone = count === 0;
        return (
          <button
            key={`${target.table}.${target.field}`}
            type="button"
            onClick={() => onSelect({ table: target.table, field: target.field })}
            title={`${target.table}.${target.field}`}
            className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs ${
              isActive
                ? "border-[var(--ui-accent)] bg-[var(--ui-accent-soft)] text-[var(--ui-accent)]"
                : "border-[var(--ui-border)] bg-[var(--ui-surface)] hover:bg-[var(--ui-surface-subtle)] bg-[var(--ui-surface)]"
            }`}
          >
            {isDone ? (
              <span className="inline-flex text-[var(--state-success-text)]">
                <Icon name="check" size={14} />
              </span>
            ) : (
              <span
                className={
                  target.severity_if_missing === "ERROR"
                    ? "text-[var(--state-error-text)]"
                    : "text-[var(--state-warning-text)]"
                }
              >
                {count ?? "…"}
              </span>
            )}
            <span>
              {target.label}の{verb}
            </span>
          </button>
        );
      })}
    </div>
  );
}
