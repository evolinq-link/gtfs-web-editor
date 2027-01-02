import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api, downloadFile } from "../../api/client";
import { Icon } from "../../components/Icon";
import { useToast } from "../../components/toastContext";

/**
 * 停留所(stops)を Excel で出し入れする。
 *
 * **`FareExcelImportExport.tsx` と同じ型。** 出力した表がそのまま取り込める
 * 形にし、当てる前に必ず結果（作成・更新される件数、行ごとのエラー）を見せる。
 *
 * **停留所が 1 件も無ければ、出力はサンプル行になる。** 何もない状態から
 * Excel だけで作り始められるようにするため。
 */
interface StopsExcelResult {
  rows: number;
  created: number;
  updated: number;
  errors: { row: number; message: string }[];
  unmatched_headers: string[];
}

export function StopsExcelImportExport({
  datasetId,
  editable,
  hasExistingStops,
  onApplied,
}: {
  datasetId: number;
  editable: boolean;
  hasExistingStops: boolean;
  onApplied: () => void;
}) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const fileInput = useRef<HTMLInputElement>(null);
  const previewSeq = useRef(0);
  const previewController = useRef<AbortController | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<StopsExcelResult | null>(null);
  const [downloading, setDownloading] = useState(false);

  const download = async () => {
    setDownloading(true);
    try {
      await downloadFile(`/api/datasets/${datasetId}/stops/excel/export`, {
        filename: hasExistingStops ? "stops.xlsx" : "stops_sample.xlsx",
      });
    } catch (error) {
      toast.showError(error);
    } finally {
      setDownloading(false);
    }
  };

  const formOf = (selected: File) => {
    const form = new FormData();
    form.append("file", selected);
    return form;
  };

  const read = useMutation({
    mutationFn: (request: { file: File; id: number; signal: AbortSignal }) =>
      api.post<StopsExcelResult>(
        `/api/datasets/${datasetId}/stops/excel/preview`,
        formOf(request.file),
        { signal: request.signal },
      ),
    onSuccess: (result, request) => {
      if (request.id !== previewSeq.current) return;
      setPreview(result);
    },
    onError: (error, request) => {
      if (request.id !== previewSeq.current) return;
      setPreview(null);
      toast.showError(error);
    },
  });

  const apply = useMutation({
    mutationFn: () =>
      api.post<StopsExcelResult>(
        `/api/datasets/${datasetId}/stops/excel/apply`,
        // **ボタンは preview が無いと押せない**ので、その時点で file も必ずある
        formOf(file as File),
      ),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      setPreview(null);
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      onApplied();
      const parts = [`作成 ${result.created} 件`, `更新 ${result.updated} 件`];
      if (result.errors.length > 0) parts.push(`エラー ${result.errors.length} 件`);
      toast.showSuccess("停留所を取り込みました", parts.join(" / "));
    },
    onError: (error) => toast.showError(error),
  });

  const chooseFile = (selected: File | null) => {
    const id = ++previewSeq.current;
    previewController.current?.abort();
    previewController.current = null;
    setFile(selected);
    setPreview(null);
    if (selected) {
      const controller = new AbortController();
      previewController.current = controller;
      read.mutate({ file: selected, id, signal: controller.signal });
    }
  };

  return (
    <div className="space-y-2 rounded border border-[var(--ui-border)] p-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">停留所を Excel で出し入れする</span>
        <button
          type="button"
          onClick={() => void download()}
          disabled={downloading}
          className="rounded border border-[var(--ui-border)] px-2 py-1 hover:bg-[var(--ui-surface-subtle)] disabled:opacity-50"
        >
          {downloading
            ? "作成中…"
            : hasExistingStops
              ? "Excel をダウンロード"
              : "サンプル Excel をダウンロード"}
        </button>
      </div>

      <p className="text-[var(--ui-text-muted)]">
        {hasExistingStops
          ? "いまの停留所を Excel にして出力します。編集してそのまま下から取り込めます。"
          : "まだ停留所がありません。サンプル入りの表をダウンロードし、書き換えて取り込むと始められます。"}
        {" "}stop_id が既にあれば更新、無ければ新規作成として扱います。新規作成の必須項目は
        停留所名だけです — stop_id を空欄にすると連番を自動で振り、緯度経度・種別も
        空欄なら既定値（東京都・停留所）で埋めます。
      </p>

      {editable && (
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileInput}
            type="file"
            accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(event) => chooseFile(event.target.files?.[0] ?? null)}
            className="text-xs"
          />
          <button
            type="button"
            onClick={() => apply.mutate()}
            disabled={preview === null || apply.isPending}
            title={preview === null ? "先にファイルを選んでください" : undefined}
            className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
          >
            {apply.isPending ? "取り込み中…" : "この内容で取り込む"}
          </button>
        </div>
      )}

      {read.isPending && <p className="text-[var(--ui-text-muted)]">読み取り中…</p>}

      {/* --- 読み取り結果（当てる前に見せる）------------------------------- */}
      {preview && (
        <div className="space-y-2 rounded border border-[var(--ui-accent)] bg-[var(--ui-accent-soft)] p-2">
          <p>
            <strong>作成 {preview.created} 件</strong>
            {" / "}
            <strong>更新 {preview.updated} 件</strong>
            {preview.errors.length > 0 && (
              <>
                {" / "}
                <strong className="text-[var(--state-error-text)]">
                  エラー {preview.errors.length} 件
                </strong>
              </>
            )}
          </p>

          {/* **黙って捨てない。** 当たらなかった見出し・行ごとのエラーを名指しで出す */}
          {preview.unmatched_headers.length > 0 && (
            <p className="inline-flex items-start gap-1.5 text-[var(--state-warning-text)]">
              <Icon name="alertTriangle" size={14} className="mt-0.5" />
              <span>当たらなかった見出し: {preview.unmatched_headers.join("、")}</span>
            </p>
          )}
          {preview.errors.length > 0 && (
            <ul className="space-y-0.5 text-[var(--state-error-text)]">
              {preview.errors.map((error) => (
                <li key={`${error.row}-${error.message}`}>
                  {error.row} 行目: {error.message}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
