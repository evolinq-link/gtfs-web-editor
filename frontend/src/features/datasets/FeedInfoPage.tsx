import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api } from "../../api/client";
import type { ColumnSpec, TableRow } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { QueryError } from "../../components/QueryError";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { disabledReason } from "../../lib/permissionReason";
import { queryKeys } from "../../lib/queryKeys";
import { useTableSpec } from "../tables/useTableData";
import { useDatasetSummary } from "./useDatasets";

/**
 * フィード情報（`feed_info.txt`）の設定画面。
 *
 * **1 行しかない表を「表」で見せない。** `feed_info` は GTFS の仕様で 1 レコード
 * であり、行の一覧＋「+ 新規」で見せると 2 行目を作れてしまう（どちらが効くのか
 * という問いを利用者に作らせる）。**設定フォーム**にすれば、その問いが生まれない。
 *
 * 入力欄は spec から作る（列・必須区分・型・候補・初期値）。ここに列名を
 * 書き写すと、仕様が変わったときに画面だけ古くなる。
 *
 * 保存は行単位（`SaveModeNotice` の row と同じ作法）。空の Dataset では
 * 作成、既にあれば更新になるが、**利用者にその区別を見せない**（「保存」だけ）。
 */
export function FeedInfoPage() {
  const params = useParams<{ ds: string }>();
  const datasetId = Number(params.ds);

  const toast = useToast();
  const queryClient = useQueryClient();
  const summary = useDatasetSummary(datasetId);
  // **この Dataset の所属 Project での実効権限を見る。** グローバルな
  // `usePermission()` はシステム管理者かどうかしか見ておらず、Project 内
  // ロール（owner/editor）を反映しない（設計書 E-11）。
  const canEdit = summary.data?.dataset.permissions.edit_gtfs ?? false;
  const profile = summary.data?.dataset.validation_profile ?? undefined;
  const spec = useTableSpec("feed_info", profile);

  const reason = disabledReason("edit_gtfs", canEdit, {
    readonly: summary.data?.dataset.is_readonly ?? false,
    busy: summary.data?.dataset.status === "importing",
  });

  const rows = useQuery({
    queryKey: queryKeys.table(datasetId, "feed_info", { page_size: 1 }),
    queryFn: () =>
      api.get<{ items: TableRow[] }>(`/api/datasets/${datasetId}/feed-info`, {
        query: { page_size: 1 },
      }),
    enabled: Number.isFinite(datasetId),
  });

  const current = rows.data?.items[0] ?? null;
  const columns = useMemo(
    () => (spec.data?.columns ?? []).filter((column) => column.editable),
    [spec.data],
  );

  const [values, setValues] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});

  // 取得できたら入力欄へ写す（保存するまでサーバへ送らない）
  useEffect(() => {
    const next: Record<string, string> = {};
    for (const column of columns) {
      const value = current?.[column.name];
      if (value === null || value === undefined) {
        // 既にある行の空欄は空欄のまま。**新規のときだけ spec の初期値を置く**
        next[column.name] = current ? "" : (column.default_value ?? "");
      } else if (typeof value === "object") {
        // `feed_info` に参照列は無いが、spec が増えたときに
        // `[object Object]` を書き込まないようにしておく
        next[column.name] = "";
      } else if (typeof value === "string") {
        next[column.name] = value;
      } else {
        // 数値・真偽値だけが残る（`String(unknown)` は使わない）
        next[column.name] =
          typeof value === "number" || typeof value === "boolean" ? String(value) : "";
      }
    }
    setValues(next);
  }, [current, columns]);

  const save = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      current
        ? api.patch<TableRow>(`/api/datasets/${datasetId}/feed-info/${current.pk}`, {
            ...payload,
            version: current.version,
          })
        : api.post<TableRow>(`/api/datasets/${datasetId}/feed-info`, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.tableAll(datasetId, "feed_info") });
      void queryClient.invalidateQueries({ queryKey: queryKeys.datasetSummary(datasetId) });
      toast.showSuccess("保存しました");
      setErrors({});
    },
    onError: (error) => {
      const fields = fieldErrorMap(error);
      if (Object.keys(fields).length > 0) setErrors(fields);
      else toast.showError(error);
    },
  });

  // calendar.txt の全行を feed_info の有効期間に揃える（利用者が確認した
  // ときだけ呼ぶ）。calendar 側は「services の version」で守られているため、
  // 個々の行の version をここで扱う必要はない（設計書 D-7）。
  const syncCalendar = useMutation({
    mutationFn: () =>
      api.post<{ updated: number }>(`/api/datasets/${datasetId}/calendar/sync-to-feed-info`),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.dataset(datasetId) });
      toast.showSuccess(
        result.updated > 0
          ? `calendar.txt の運行期間を ${result.updated} 件更新しました`
          : "calendar.txt は既にこの期間と一致しています",
      );
    },
    onError: (error) => toast.showError(error),
  });

  // 有効期間の変更を検知したときだけ、保存前に確認ダイアログを挟む。
  // 「いいえ」を選んでも feed_info 自体の保存は行う（calendar への反映だけを見送る）。
  const [pendingSave, setPendingSave] = useState<Record<string, unknown> | null>(null);

  if (spec.isPending || rows.isPending) {
    return (
      <div className="max-w-3xl space-y-4">
        <BlockSkeleton lines={6} label="フィード情報を読み込み中…" />
      </div>
    );
  }

  if (spec.isError || rows.isError) {
    return (
      <div className="space-y-2">
        <QueryError
          message="フィード情報を取得できませんでした。"
          error={spec.error ?? rows.error}
          onRetry={() => {
            void spec.refetch();
            void rows.refetch();
          }}
        />
        <Link
          to={`/datasets/${datasetId}`}
          className="text-sm text-sky-700 hover:underline dark:text-sky-400"
        >
          Dataset の概要へ
        </Link>
      </div>
    );
  }

  const submit = () => {
    const payload: Record<string, unknown> = {};
    for (const column of columns) {
      const raw = (values[column.name] ?? "").trim();
      payload[column.name] = raw === "" ? null : raw;
    }

    // 既存の feed_info があり、有効期間（開始・終了のどちらか）を変えた
    // ときだけ、calendar.txt も揃えるか確認する。新規作成時は「揃える先」の
    // 既存データが無いので確認の意味が無い。
    const startChanged =
      current !== null && payload.feed_start_date !== (current.feed_start_date ?? null);
    const endChanged =
      current !== null && payload.feed_end_date !== (current.feed_end_date ?? null);

    if (startChanged || endChanged) {
      setPendingSave(payload);
      return;
    }
    save.mutate(payload);
  };

  const confirmSave = (syncCalendarAfter: boolean) => {
    if (pendingSave === null) return;
    const payload = pendingSave;
    setPendingSave(null);
    save.mutate(payload, {
      onSuccess: () => {
        if (syncCalendarAfter) syncCalendar.mutate();
      },
    });
  };

  return (
    <div className="max-w-3xl space-y-4">
      <header>
        <h1 className="text-lg font-semibold">
          {spec.data?.label ?? "フィード情報"}
          <span className="ml-2 text-sm font-normal text-slate-500">feed_info.txt</span>
        </h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          提供者・言語・有効期間・版を設定します。
          <strong className="ml-1">GTFS ではこのファイルは 1 件だけ</strong>
          なので、表ではなくこの画面で編集します。
        </p>
      </header>

      <div className="grid gap-3 rounded border border-slate-200 p-4 sm:grid-cols-2 dark:border-slate-800">
        {columns.map((column) => (
          <Field
            key={column.name}
            column={column}
            value={values[column.name] ?? ""}
            error={errors[column.name]}
            disabled={reason !== null}
            onChange={(next) => setValues((previous) => ({ ...previous, [column.name]: next }))}
          />
        ))}
      </div>

      {save.isError && Object.keys(errors).length === 0 && (
        <p className="text-xs text-rose-700 dark:text-rose-400">
          {ApiError.is(save.error) ? describeError(save.error).message : "保存できませんでした。"}
        </p>
      )}

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={submit}
          disabled={reason !== null || save.isPending}
          title={reason ?? undefined}
          className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
        >
          {save.isPending ? "保存中…" : "保存"}
        </button>
        {reason && <span className="text-xs text-slate-500 dark:text-slate-400">{reason}</span>}
        {!current && !reason && (
          <span className="text-xs text-slate-500 dark:text-slate-400">
            まだ未設定です。保存すると作成します。
          </span>
        )}
      </div>

      <ConfirmDialog
        open={pendingSave !== null}
        title="calendar.txt の運行期間も更新しますか？"
        confirmLabel="はい"
        cancelLabel="いいえ"
        busy={save.isPending}
        onConfirm={() => confirmSave(true)}
        onCancel={() => confirmSave(false)}
      >
        有効期間（開始日・終了日）を変更しました。この Dataset の calendar.txt
        の運行期間も、この期間に合わせて更新しますか？
        <br />
        「いいえ」を選んでも feed_info.txt の保存は行われます（calendar.txt
        だけそのまま残ります）。
      </ConfirmDialog>
    </div>
  );
}

function Field({
  column,
  value,
  error,
  disabled,
  onChange,
}: {
  column: ColumnSpec;
  value: string;
  error: string | undefined;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  const listId = column.suggestions.length > 0 ? `feed-info-${column.name}` : undefined;

  return (
    <label className="block text-xs sm:col-span-1">
      <span className="text-slate-600 dark:text-slate-300">
        {column.label}
        {column.requirement === "必須" && (
          <span className="ml-1 text-rose-700 dark:text-rose-400">*</span>
        )}
      </span>
      {column.enum_values.length > 0 ? (
        <select
          value={value}
          onChange={(event) => onChange(event.target.value)}
          disabled={disabled}
          className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
        >
          <option value="">（なし）</option>
          {column.enum_values.map((item) => (
            <option key={String(item.value)} value={String(item.value)}>
              {item.value}. {item.label}
            </option>
          ))}
        </select>
      ) : (
        <input
          value={value}
          onChange={(event) => onChange(event.target.value)}
          disabled={disabled}
          list={listId}
          placeholder={column.type === "date" ? "YYYYMMDD" : (column.suggestions[0] ?? "")}
          className={`mt-0.5 w-full rounded border px-2 py-1 text-sm disabled:opacity-60 dark:bg-slate-900 ${
            error
              ? "border-rose-400 dark:border-rose-600"
              : "border-slate-300 dark:border-slate-700"
          }`}
        />
      )}
      {listId && (
        <datalist id={listId}>
          {column.suggestions.map((item) => (
            <option key={item} value={item} />
          ))}
        </datalist>
      )}
      {error ? (
        <span className="text-[11px] text-rose-700 dark:text-rose-400">{error}</span>
      ) : (
        column.description && (
          <span className="text-[11px] text-slate-500 dark:text-slate-400">
            {column.description}
          </span>
        )
      )}
    </label>
  );
}
