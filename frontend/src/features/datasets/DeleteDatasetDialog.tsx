import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError } from "../../api/client";
import type { Dataset } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { useDeleteDataset } from "./useDatasets";

/**
 * Dataset の削除（要件16）。
 *
 * **元に戻せない、最も重い操作。** 配下の GTFS データが全部消える
 * （`stop_times` は数百万行になりうる）。`ConfirmDialog` の警告文だけでは
 * 誤操作を防ぎきれないと判断し、**Dataset 名を打たせてから**でないと
 * 削除ボタンを押せないようにする。
 */
export function DeleteDatasetDialog({
  dataset,
  open,
  onClose,
  onDeleted,
}: {
  dataset: Dataset;
  open: boolean;
  onClose: () => void;
  /** 削除後に呼ぶ。Dataset 自身の画面から呼ぶ場合は一覧へ戻す等に使う。 */
  onDeleted?: () => void;
}) {
  const toast = useToast();
  const navigate = useNavigate();
  const [confirmText, setConfirmText] = useState("");
  const [error, setError] = useState<string | null>(null);

  const remove = useDeleteDataset();

  const totalRows = Object.values(dataset.row_counts).reduce(
    (sum, n) => sum + n,
    0,
  );

  const handleClose = () => {
    setConfirmText("");
    setError(null);
    onClose();
  };

  return (
    <ConfirmDialog
      open={open}
      title={`${dataset.name} を削除`}
      confirmLabel="削除する"
      destructive
      busy={remove.isPending}
      disabledReason={
        confirmText !== dataset.name
          ? `確認のため Dataset 名「${dataset.name}」を入力してください。`
          : null
      }
      onConfirm={() => {
        setError(null);
        remove.mutate(
          { datasetId: dataset.id, version: dataset.version },
          {
            onSuccess: () => {
              toast.showSuccess(
                "削除しました",
                `${dataset.name} と配下のデータをすべて削除しました。`,
              );
              handleClose();
              if (onDeleted) {
                onDeleted();
              } else {
                void navigate(
                  dataset.project ? `/projects/${dataset.project.id}` : "/",
                );
              }
            },
            onError: (failure) => {
              setError(
                ApiError.is(failure)
                  ? describeError(failure).message
                  : "削除できませんでした。",
              );
            },
          },
        );
      }}
      onCancel={handleClose}
    >
      <div className="space-y-3">
        <p className="rounded border border-rose-300 bg-rose-50 px-3 py-2 text-rose-900 dark:border-rose-800 dark:bg-rose-950 dark:text-rose-100">
          <strong>元に戻せません。</strong> この Dataset に取り込まれた GTFS
          データ
          {totalRows > 0
            ? `（${totalRows.toLocaleString()} 行）`
            : "（取り込み前）"}
          と、出力履歴・監査ログ以外のすべての付随データが削除されます。
        </p>
        <label className="block text-sm">
          確認のため、Dataset 名「{dataset.name}」を入力してください
          <input
            value={confirmText}
            onChange={(event) => setConfirmText(event.target.value)}
            autoFocus
            className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
        </label>
        {error && (
          <p className="text-xs text-rose-700 dark:text-rose-400">{error}</p>
        )}
      </div>
    </ConfirmDialog>
  );
}
