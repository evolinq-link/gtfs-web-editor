import { useEffect, useState } from "react";

import { ConfirmDialog } from "../../components/ConfirmDialog";
import { useToast } from "../../components/toastContext";
import { useCreateRow, useUpdateRow } from "../tables/useTableMutations";
import { useNextId } from "../tables/useNextId";

/**
 * 新しい経路（Shape）をこの便のために作る（要件21）。
 *
 * **形状は便に対して割り当てるもの。** 便編集画面（TripEditorPage）と
 * 便の一覧（GTFS テーブル編集画面の `trips`）の両方から、同じ手順で開ける
 * ようにするための共有ダイアログである。
 *
 * ID の採番は機械に任せきりにしない。提案は出すが、確定は利用者にさせる
 * （`useNextId` と同じ方針 / UI 設計 6-1）。作成した形状はすぐこの便に割り当て、
 * `?seed=1` 付きで Shape Editor を開く。そこでは「選んだ便の停留所を直線で
 * 結ぶ」と同じ処理が自動で 1 度だけ走り、下書きがこの便の停留所を結んだ
 * 経路で始まる（経路探索エンジンの設定は不要）。
 */
export function CreateShapeForTripDialog({
  datasetId,
  tripPk,
  tripVersion,
  onClose,
  onCreated,
}: {
  datasetId: number;
  tripPk: number;
  tripVersion: number | null;
  onClose: () => void;
  onCreated: (shapePk: number) => void;
}) {
  const suggestion = useNextId(datasetId, "shapes", null, "", true);
  const [shapeId, setShapeId] = useState("");
  const create = useCreateRow(datasetId, "shapes", "shapes");
  const updateTripShape = useUpdateRow(datasetId, "trips", "trips");
  const toast = useToast();

  useEffect(() => {
    const suggested = suggestion.data?.values["shape_id"];
    if (suggested) setShapeId(suggested);
  }, [suggestion.data]);

  const busy = create.isPending || updateTripShape.isPending;

  const submit = async () => {
    const trimmed = shapeId.trim();
    if (trimmed === "" || tripVersion === null) return;
    try {
      const created = await create.mutateAsync({ shape_id: trimmed });
      await updateTripShape.mutateAsync({
        pk: tripPk,
        values: { shape_id_pk: created.pk },
        version: tripVersion,
      });
      onCreated(created.pk);
    } catch (error) {
      toast.showError(error);
    }
  };

  return (
    <ConfirmDialog
      open
      title="この便の停留所から経路を作る"
      confirmLabel="作成して編集を開く"
      busy={busy}
      disabledReason={
        shapeId.trim() === ""
          ? "形状 ID を入力してください。"
          : tripVersion === null
            ? "便の情報を取得しています…"
            : null
      }
      onCancel={onClose}
      onConfirm={() => void submit()}
    >
      <div className="space-y-2 text-sm">
        <label className="block">
          形状 ID
          <input
            value={shapeId}
            onChange={(event) => setShapeId(event.target.value)}
            autoFocus
            className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
          />
        </label>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          空の形状を作ってこの便に割り当て、この便の停留所を直線で結んだ下書きで
          形状編集画面を開きます（経路探索エンジンの設定は不要です）。内容は保存するまで確定しません。
        </p>
      </div>
    </ConfirmDialog>
  );
}

export default CreateShapeForTripDialog;
