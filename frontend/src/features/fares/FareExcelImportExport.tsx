import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api, downloadFile } from "../../api/client";
import { Icon } from "../../components/Icon";
import { useToast } from "../../components/toastContext";

/**
 * 運賃表を Excel で出し入れする(路線を選択して Excel 出力・Excel 取り込み)。
 *
 * **見出しは停留所そのもの(停車順)。** ダウンロードした表に金額を入れて、
 * そのまま取り込める形にする — 貼り付け取り込み(TSV)に代わる導線。
 *
 * **当てる前に必ず結果を見せる。** 見出しがどの停留所に当たったか、読めなかった
 * マスはどこか、表に出てこない停留所はどれか。空欄として通すと運賃が消える。
 */
interface Preview {
  route: { pk: number; name: string };
  stops: number;
  entries: {
    origin_id: string;
    destination_id: string;
    origin_label: string;
    destination_label: string;
    price: string;
  }[];
  prices: string[];
  warnings: string[];
  unmatched_headers: string[];
  stops_not_in_table: { pk: number; stop_name: string }[];
}

export function FareExcelImportExport({
  datasetId,
  routePk,
  editable,
  onApplied,
}: {
  datasetId: number;
  routePk: number;
  editable: boolean;
  onApplied: () => void;
}) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const fileInput = useRef<HTMLInputElement>(null);
  const previewSeq = useRef(0);
  const previewController = useRef<AbortController | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [downloading, setDownloading] = useState(false);

  const download = async () => {
    setDownloading(true);
    try {
      await downloadFile(
        `/api/datasets/${datasetId}/fares/excel/export?route_pk=${routePk}`,
        { filename: `fares_route_${routePk}.xlsx` },
      );
    } catch (error) {
      toast.showError(error);
    } finally {
      setDownloading(false);
    }
  };

  const formOf = (selected: File) => {
    const form = new FormData();
    form.append("route_pk", String(routePk));
    form.append("file", selected);
    return form;
  };

  const read = useMutation({
    mutationFn: (request: { file: File; id: number; signal: AbortSignal }) =>
      api.post<Preview>(
        `/api/datasets/${datasetId}/fares/excel/preview`,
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
      api.post<{ assigned_stops: number; pairs: number }>(
        `/api/datasets/${datasetId}/fares/excel/apply`,
        // **ボタンは preview が無いと押せない**ので、その時点で file も必ずある
        formOf(file as File),
      ),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      setPreview(null);
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      onApplied();
      toast.showSuccess(
        "運賃表を取り込みました",
        `停留所 ${result.assigned_stops} 件 / 組 ${result.pairs} 件`,
      );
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
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-medium">運賃表を Excel で出し入れする</span>
        <button
          type="button"
          onClick={() => void download()}
          disabled={downloading}
          className="rounded border border-[var(--ui-border)] px-2 py-1 hover:bg-[var(--ui-surface-subtle)] disabled:opacity-50"
        >
          {downloading ? "作成中…" : "Excel をダウンロード"}
        </button>
      </div>

      <p className="text-xs text-[var(--ui-text-muted)]">
        ダウンロードした表(見出しは停留所名・停車順、マスはいまの運賃)に金額を入れて、
        そのまま下から取り込めます。
      </p>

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
          disabled={!editable || preview === null || apply.isPending}
          title={preview === null ? "先にファイルを選んでください" : undefined}
          className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
        >
          {apply.isPending ? "取り込み中…" : "この内容で取り込む"}
        </button>
      </div>

      {read.isPending && (
        <p className="text-xs text-[var(--ui-text-muted)]">読み取り中…</p>
      )}

      {/* --- 読み取り結果(当てる前に見せる)------------------------------- */}
      {preview && (
        <div className="space-y-2 rounded border border-[var(--ui-accent)] bg-[var(--ui-accent-soft)] p-2 text-xs">
          <p>
            <strong>{preview.stops} 停留所</strong>
            {" / "}
            <strong>{preview.entries.length} 組</strong>
            {" / 金額 "}
            {preview.prices.join("、")} 円
          </p>

          {/* **黙って捨てない。** 当たらなかった見出し・読めなかったものを名指しで出す */}
          {preview.unmatched_headers.length > 0 && (
            <p className="inline-flex items-start gap-1.5 text-[var(--state-warning-text)]">
              <Icon name="alertTriangle" size={14} className="mt-0.5" />
              <span>当たらなかった見出し: {preview.unmatched_headers.join("、")}</span>
            </p>
          )}
          {preview.warnings.length > 0 && (
            <ul className="space-y-0.5 text-[var(--state-warning-text)]">
              {preview.warnings.map((warning) => (
                <li key={warning} className="inline-flex items-start gap-1.5">
                  <Icon name="alertTriangle" size={14} className="mt-0.5" />
                  <span>{warning}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
