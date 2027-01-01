import { useEffect, useState } from "react";

import { ApiError } from "../../api/client";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { TableSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import { formatBytes } from "../imports/useImport";
import type { GisLayerType } from "./gisLayerTypes";
import {
  GIS_LAYER_LABELS,
  GIS_LAYER_TYPES,
  PREFECTURES,
  REINFOLIB_REQUIRES_YEAR,
  REINFOLIB_SUPPORTED_LAYER_TYPES,
  prefectureName,
} from "./gisLayerTypes";
import type { GisImportBatch } from "./useGisLayers";
import {
  useCreateGisImport,
  useDeleteGisImport,
  useFetchGisImport,
  useGisImportBatches,
  useReinfolibStatus,
} from "./useGisLayers";

/**
 * GIS分析レイヤの取り込み(S-XX / 管理者専用)。
 *
 * **全国共通の参照データであり、特定の Project には属さない。** 国土数値情報
 * 等が配布する Shapefile 一式(.shp/.shx/.dbf/.prj)を ZIP のままアップロード
 * する。取り込みは Job として非同期に進み、この画面では履歴だけを追う
 * （進捗そのものは `/jobs` を見る）。
 *
 * どの都道府県・種別を Project で実際に表示するかは、この画面ではなく
 * 各 Project の詳細画面（GISレイヤ設定カード）で決める。
 */

const STATUS_LABELS: Record<GisImportBatch["status"], string> = {
  processing: "処理中",
  completed: "完了",
  failed: "失敗",
};

const STATUS_BADGES: Record<GisImportBatch["status"], string> = {
  processing: "bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-300",
  completed: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  failed: "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300",
};

const SOURCE_LABELS: Record<GisImportBatch["source"], string> = {
  upload: "アップロード",
  api: "自動取得",
};

const SOURCE_BADGES: Record<GisImportBatch["source"], string> = {
  upload: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  api: "bg-violet-100 text-violet-800 dark:bg-violet-950 dark:text-violet-300",
};

export function GisLayerImportsPage() {
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<GisImportBatch | null>(null);

  const batches = useGisImportBatches(page);
  const deleteBatch = useDeleteGisImport();
  const toast = useToast();

  const items = batches.data?.items ?? [];

  return (
    <div>
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-base font-semibold">GISレイヤの取り込み</h1>
          <p className="mt-0.5 text-sm text-slate-600 dark:text-slate-400">
            人口メッシュ・学校・医療機関などの全国共通データを、Shapefile(.zip)
            のまま取り込みます。Project で表示するかどうかは、各 Project の
            詳細画面で設定します。
          </p>
        </div>
        <button
          type="button"
          onClick={() => setCreating(true)}
          className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700"
        >
          + 取り込む
        </button>
      </div>

      <div className="mt-3 overflow-hidden rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        {batches.isPending ? (
          <TableSkeleton rows={4} columns={6} label="取り込み履歴を読み込み中…" />
        ) : batches.isError ? (
          <div className="px-4 py-8 text-center text-sm text-rose-700 dark:text-rose-400">
            {ApiError.is(batches.error)
              ? describeError(batches.error).message
              : "取り込み履歴を取得できませんでした。"}
          </div>
        ) : items.length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-slate-500 dark:text-slate-400">
            まだ何も取り込んでいません。
          </p>
        ) : (
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 text-left text-xs text-slate-500 dark:border-slate-800">
              <tr>
                <th className="px-3 py-2 font-medium">種別</th>
                <th className="px-3 py-2 font-medium">都道府県</th>
                <th className="px-3 py-2 font-medium">取得元</th>
                <th className="px-3 py-2 font-medium">状態</th>
                <th className="px-3 py-2 font-medium">件数</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {items.map((batch) => (
                <tr
                  key={batch.id}
                  className="border-b border-slate-100 last:border-0 dark:border-slate-800"
                >
                  <td className="px-3 py-2 font-medium">{GIS_LAYER_LABELS[batch.layer_type]}</td>
                  <td className="px-3 py-2">{prefectureName(batch.prefecture_code)}</td>
                  <td className="px-3 py-2">
                    <span
                      className={`rounded px-1.5 py-0.5 text-xs ${SOURCE_BADGES[batch.source]}`}
                    >
                      {SOURCE_LABELS[batch.source]}
                    </span>
                    <div className="mt-0.5 text-xs text-slate-500">{batch.source_filename}</div>
                  </td>
                  <td className="px-3 py-2">
                    <span
                      className={`rounded px-1.5 py-0.5 text-xs ${STATUS_BADGES[batch.status]}`}
                      title={batch.error_message ?? undefined}
                    >
                      {STATUS_LABELS[batch.status]}
                    </span>
                  </td>
                  <td className="px-3 py-2 tabular-nums">
                    {batch.status === "completed" ? batch.row_count.toLocaleString() : "—"}
                  </td>
                  <td className="px-3 py-2 text-right">
                    <button
                      type="button"
                      onClick={() => setDeleteTarget(batch)}
                      className="rounded px-2 py-1 text-xs text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950"
                    >
                      削除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {batches.data && (batches.data.has_more || page > 1) && (
        <div className="mt-2 flex justify-end gap-2 text-xs">
          <button
            type="button"
            onClick={() => setPage((value) => Math.max(1, value - 1))}
            disabled={page <= 1}
            className="rounded border border-slate-300 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
          >
            前へ
          </button>
          <button
            type="button"
            onClick={() => setPage((value) => value + 1)}
            disabled={!batches.data.has_more}
            className="rounded border border-slate-300 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
          >
            次へ
          </button>
        </div>
      )}

      {creating && (
        <CreateGisImportDialog
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            toast.showSuccess(
              "取り込みを開始しました",
              "完了まで少し時間がかかります（処理状況は下の一覧で確認できます）。",
            );
          }}
        />
      )}

      {deleteTarget && (
        <ConfirmDialog
          open
          title={`「${GIS_LAYER_LABELS[deleteTarget.layer_type]} / ${prefectureName(
            deleteTarget.prefecture_code,
          )}」を削除`}
          confirmLabel="削除"
          destructive
          busy={deleteBatch.isPending}
          onConfirm={() =>
            deleteBatch.mutate(deleteTarget.id, {
              onSuccess: () => {
                toast.showSuccess("取り込みを削除しました");
                setDeleteTarget(null);
              },
              onError: (error) => {
                toast.showError(error);
                setDeleteTarget(null);
              },
            })
          }
          onCancel={() => setDeleteTarget(null)}
        >
          <p>取り込んだデータもすべて削除されます。元に戻せません。</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

const MAX_UPLOAD_HINT = 512 * 1024 * 1024;
const CURRENT_YEAR = new Date().getFullYear();

type ImportSource = "upload" | "fetch";

function CreateGisImportDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: () => void;
}) {
  const reinfolibStatus = useReinfolibStatus();
  const reinfolibConfigured = reinfolibStatus.data?.configured ?? false;

  const [source, setSource] = useState<ImportSource>("upload");
  const [layerType, setLayerType] = useState<GisLayerType>(GIS_LAYER_TYPES[0]);
  const [prefectureCode, setPrefectureCode] = useState(PREFECTURES[0]?.code ?? "01");
  const [year, setYear] = useState(CURRENT_YEAR);
  const [file, setFile] = useState<File | null>(null);

  const create = useCreateGisImport();
  const fetchImport = useFetchGisImport();
  const toast = useToast();

  // 自動取得は6種類のみに対応する。標高・傾斜度メッシュを選んだまま
  // 自動取得へ切り替えた場合は、対応している種別へ寄せる
  useEffect(() => {
    if (source === "fetch" && !REINFOLIB_SUPPORTED_LAYER_TYPES.includes(layerType)) {
      setLayerType(REINFOLIB_SUPPORTED_LAYER_TYPES[0] ?? "school");
    }
  }, [source, layerType]);

  const mutation = source === "upload" ? create : fetchImport;
  const display = mutation.error ? describeError(mutation.error) : null;
  const requiresYear = source === "fetch" && REINFOLIB_REQUIRES_YEAR[layerType];

  const disabledReason =
    source === "upload"
      ? file
        ? null
        : "Shapefile(.zip) を選択してください。"
      : null;

  return (
    <ConfirmDialog
      open
      title="GISレイヤを取り込む"
      confirmLabel="取り込む"
      busy={mutation.isPending}
      disabledReason={disabledReason}
      onConfirm={() => {
        if (source === "upload") {
          if (!file) return;
          create.mutate(
            { layerType, prefectureCode, file },
            {
              onSuccess: () => onCreated(),
              onError: (error) => toast.showError(error),
            },
          );
        } else {
          fetchImport.mutate(
            { layerType, prefectureCode, ...(requiresYear ? { year } : {}) },
            {
              onSuccess: () => onCreated(),
              onError: (error) => toast.showError(error),
            },
          );
        }
      }}
      onCancel={onClose}
    >
      <div className="flex flex-col gap-3">
        <fieldset>
          <legend className="block text-sm font-medium">取得元</legend>
          <div className="mt-1 flex gap-3 text-sm">
            <label className="flex items-center gap-1.5">
              <input
                type="radio"
                name="gis-import-source"
                checked={source === "upload"}
                onChange={() => setSource("upload")}
              />
              Shapefile(.zip) をアップロード
            </label>
            <label
              className={`flex items-center gap-1.5 ${
                reinfolibConfigured ? "" : "text-slate-400"
              }`}
            >
              <input
                type="radio"
                name="gis-import-source"
                checked={source === "fetch"}
                disabled={!reinfolibConfigured}
                onChange={() => setSource("fetch")}
              />
              不動産情報ライブラリから自動取得
            </label>
          </div>
          {!reinfolibConfigured && (
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              自動取得はAPIキーが未設定のため利用できません(管理者にお問い合わせください)。
            </p>
          )}
        </fieldset>

        <div>
          <label htmlFor="gis-layer-type" className="block text-sm font-medium">
            対象データ
          </label>
          <select
            id="gis-layer-type"
            value={layerType}
            onChange={(event) => setLayerType(event.target.value as typeof layerType)}
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
          >
            {(source === "fetch" ? REINFOLIB_SUPPORTED_LAYER_TYPES : GIS_LAYER_TYPES).map(
              (value) => (
                <option key={value} value={value}>
                  {GIS_LAYER_LABELS[value]}
                </option>
              ),
            )}
          </select>
          {source === "fetch" && (
            <p className="mt-1 text-xs text-slate-500">
              標高・傾斜度メッシュは自動取得に対応していません(アップロードを使ってください)。
            </p>
          )}
        </div>

        <div>
          <label htmlFor="gis-prefecture" className="block text-sm font-medium">
            都道府県
          </label>
          <select
            id="gis-prefecture"
            value={prefectureCode}
            onChange={(event) => setPrefectureCode(event.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
          >
            {PREFECTURES.map((pref) => (
              <option key={pref.code} value={pref.code}>
                {pref.name}
              </option>
            ))}
          </select>
        </div>

        {requiresYear && (
          <div>
            <label htmlFor="gis-year" className="block text-sm font-medium">
              年度
            </label>
            <input
              id="gis-year"
              type="number"
              value={year}
              min={1995}
              max={CURRENT_YEAR}
              onChange={(event) => setYear(Number(event.target.value))}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
            />
          </div>
        )}

        {source === "upload" ? (
          <div>
            <label htmlFor="gis-file" className="block text-sm font-medium">
              Shapefile(.zip) <span className="text-red-600">*</span>
            </label>
            <input
              id="gis-file"
              type="file"
              accept=".zip"
              required
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              className="mt-1 w-full text-sm"
            />
            <p className="mt-1 text-xs text-slate-500">
              .shp / .shx / .dbf / .prj を含む一式を ZIP にまとめてください（座標系(.prj)は
              必須です）。上限 {formatBytes(MAX_UPLOAD_HINT)} 程度まで。
            </p>
            {file && (
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                {file.name}（{formatBytes(file.size)}）
              </p>
            )}
          </div>
        ) : (
          <p className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200">
            都道府県によっては、取得に数十分〜数時間かかることがあります(不動産情報
            ライブラリが都道府県単位の一括取得に対応していないため、地図タイル単位で
            少しずつ取得します)。完了までこの画面を開いたままにする必要はありません
            （進捗は「処理」画面で確認できます）。
          </p>
        )}

        {display && display.presentation !== "toast" && (
          <p
            role="alert"
            className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100"
          >
            {display.message}
          </p>
        )}
      </div>
    </ConfirmDialog>
  );
}
