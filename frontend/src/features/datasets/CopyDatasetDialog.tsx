import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError, api } from "../../api/client";
import type { Dataset } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "../../lib/queryKeys";

/**
 * Dataset の複製（設計書 E-11 / UI 設計 3章）。
 *
 * **ダイヤ改正のたびに全部を打ち直させない。** 改正で変わるのは時刻と一部の便で
 * あり、事業者・停留所・路線はほとんど変わらない。
 *
 * 範囲は**累積の 3 段階**にしている。任意の組み合わせを選ばせると参照切れの
 * Dataset を作れてしまう（便は路線と運行日を要求する）。段階なら構造上あり得ない。
 *
 * **引き継がないものを先に書く。** 原本 ZIP と Validation の結果は複製に含まれない。
 * 「複製したから検査済み」と受け取られると、未検査のデータを出力してしまう。
 */

interface CopyResponse {
  dataset: Dataset;
  source_dataset_id: number;
  depth: string;
  copied_rows: Record<string, number>;
  notes: string[];
}

type Depth = "agency" | "network" | "all";

const DEPTHS: { value: Depth; label: string; detail: string }[] = [
  {
    value: "agency",
    label: "事業者情報だけ",
    detail: "事業者・提供者情報・権利表記。停留所や路線は空のまま",
  },
  {
    value: "network",
    label: "＋ 停留所・路線",
    detail: "停留所・路線・形状まで。便と時刻はこれから作る（改正で作り直す部分）",
  },
  {
    value: "all",
    label: "＋ 便・時刻（全部）",
    detail: "便・停車時刻・運行日・運賃・読み仮名まで。そこから差分を直す",
  },
];

export function CopyDatasetDialog({
  source,
  open,
  onClose,
}: {
  source: Dataset;
  open: boolean;
  onClose: () => void;
}) {
  const toast = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [name, setName] = useState("");
  const [depth, setDepth] = useState<Depth>("network");
  const [error, setError] = useState<string | null>(null);

  // 開くたびに名前を作り直す。前回の入力が残っていると別の Dataset を
  // 複製するときに前の名前を書き込みかける
  useEffect(() => {
    if (open) {
      setName(`${source.name} の複製`);
      setDepth("network");
      setError(null);
    }
  }, [open, source.name]);

  const copy = useMutation({
    mutationFn: (payload: { name: string; depth: Depth }) =>
      api.post<CopyResponse>(`/api/datasets/${source.id}/copy`, payload),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.datasets() });
      const rows = Object.values(result.copied_rows).reduce((total, count) => total + count, 0);
      toast.showSuccess("複製しました", `${rows.toLocaleString()} 行を引き継ぎました`);
      onClose();
      void navigate(`/datasets/${result.dataset.id}`);
    },
    onError: (failure) => {
      setError(ApiError.is(failure) ? describeError(failure).message : "複製できませんでした。");
    },
  });

  return (
    <ConfirmDialog
      open={open}
      title={`${source.name} を複製`}
      confirmLabel="複製する"
      busy={copy.isPending}
      disabledReason={name.trim() === "" ? "新しい Dataset の名前を入れてください。" : null}
      onConfirm={() => {
        setError(null);
        copy.mutate({ name: name.trim(), depth });
      }}
      onCancel={onClose}
    >
      <div className="space-y-3">
        <label className="block text-sm">
          <span className="text-slate-600 dark:text-slate-300">新しい Dataset の名前</span>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            autoFocus
            className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
        </label>

        <fieldset className="space-y-1">
          <legend className="text-sm text-slate-600 dark:text-slate-300">引き継ぐ範囲</legend>
          {DEPTHS.map((item) => (
            <label
              key={item.value}
              className="flex cursor-pointer items-start gap-2 rounded border border-slate-200 px-2 py-1.5 text-sm hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-900"
            >
              <input
                type="radio"
                name="copy-depth"
                value={item.value}
                checked={depth === item.value}
                onChange={() => setDepth(item.value)}
                className="mt-1"
              />
              <span>
                <span className="font-medium">{item.label}</span>
                <span className="block text-xs text-slate-500 dark:text-slate-400">
                  {item.detail}
                </span>
              </span>
            </label>
          ))}
        </fieldset>

        {/* **引き継がないものを先に伝える。**「複製したから検査済み」と
            受け取られると、未検査のデータを出力してしまう */}
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
          <strong>原本 ZIP と品質チェックの結果は引き継ぎません。</strong>
          複製後に品質チェックを実行してください。版とプロファイルの設定は引き継ぎます。
        </p>

        {error && <p className="text-xs text-rose-700 dark:text-rose-400">{error}</p>}
      </div>
    </ConfirmDialog>
  );
}
