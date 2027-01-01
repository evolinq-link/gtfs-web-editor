import { useState } from "react";
import { Link } from "react-router-dom";

import type {
  Dataset,
  ExportTargetSpec,
  GtfsJpVersion,
  ValidationProfile,
} from "../../api/types";
import { useToast } from "../../components/toastContext";
import { disabledReason } from "../../lib/permissionReason";
import { useUpdateDatasetSpec } from "./useDatasets";

/**
 * 概要の「仕様の版」カード（設計書 A-5-6）。取り込み元の版・検証プロファイル・
 * 出力する版を見せ、直せるようにする。
 *
 * **版の判定は推定である。** 取り込み結果は「確度が低い判定です。概要画面で直せます」と
 * 案内するので、ここに直す入口が無いと行き止まりになる（以前は「後で編集可能に」と
 * 書いてあるだけだった）。
 *
 * - 取り込み元の版を変えると、検証プロファイルもそれに合わせて変わる
 *   （サーバの `update_spec_settings`）。プロファイルを個別に選べばそちらが優先
 * - **再検証は自動では走らせない。** 数百万行の再検査になりうるため、
 *   `revalidation_recommended` のときに品質チェックへの導線を出す
 */

const VERSION_LABELS: Record<GtfsJpVersion, string> = {
  jp_1: "GTFS-JP 初版",
  jp_2: "GTFS-JP 第2版",
  jp_3: "GTFS-JP 第3版",
  jp_4: "GTFS-JP 第4.0版",
  international: "GTFS 国際標準",
  unknown: "判定できず",
};

const PROFILE_LABELS: Record<ValidationProfile, string> = {
  gtfs_jp_4: "GTFS-JP 第4.0版",
  gtfs_jp_3: "GTFS-JP 第3版",
  international: "GTFS 国際標準",
};

const EXPORT_LABELS: Record<ExportTargetSpec, string> = {
  gtfs_jp_4: "GTFS-JP 第4.0版",
  gtfs_jp_3: "GTFS-JP 第3版（旧版のファイルも出す）",
  international: "GTFS Schedule（国際標準）",
  as_imported: "取り込んだ構成のまま",
};

/** 出力する版が未設定のとき、サーバは第4.0版で出す（`export_service.resolve_target_spec`）。 */
const DEFAULT_EXPORT: ExportTargetSpec = "gtfs_jp_4";

/** プロファイルを「版に合わせる」ときの値（送らない＝サーバが版から決める）。 */
const FOLLOW_VERSION = "";

export function SpecSettingsCard({ dataset }: { dataset: Dataset }) {
  const [editing, setEditing] = useState(false);
  const [revalidate, setRevalidate] = useState(false);
  const reason = disabledReason("edit_gtfs", dataset.permissions.edit_gtfs, {
    readonly: dataset.is_readonly,
    busy: dataset.status === "importing",
  });

  return (
    <section className="rounded border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
      <div className="mb-2 flex items-baseline gap-2">
        <h2 className="text-xs font-semibold tracking-wide text-slate-500 dark:text-slate-400">
          仕様の版
        </h2>
        {!editing && (
          <button
            type="button"
            onClick={() => setEditing(true)}
            disabled={reason !== null}
            title={reason ?? "版・検証プロファイル・出力する版を変更します"}
            className="ml-auto rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-50 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            変更
          </button>
        )}
      </div>

      {editing ? (
        <SpecForm
          dataset={dataset}
          onDone={(recommended) => {
            setEditing(false);
            setRevalidate(recommended);
          }}
          onCancel={() => setEditing(false)}
        />
      ) : (
        <>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 text-sm">
            <dt className="text-slate-500 dark:text-slate-400">取り込み元</dt>
            <dd>{dataset.gtfs_jp_version ? VERSION_LABELS[dataset.gtfs_jp_version] : "—"}</dd>
            <dt className="text-slate-500 dark:text-slate-400">検証</dt>
            <dd>{dataset.validation_profile ? PROFILE_LABELS[dataset.validation_profile] : "—"}</dd>
            <dt className="text-slate-500 dark:text-slate-400">出力</dt>
            <dd>
              {dataset.export_target_spec
                ? EXPORT_LABELS[dataset.export_target_spec]
                : `${EXPORT_LABELS[DEFAULT_EXPORT]}（既定）`}
            </dd>
            {dataset.fare_attributes_exempt && (
              <>
                <dt className="text-slate-500 dark:text-slate-400">運賃</dt>
                <dd>複雑な運賃のみ（fare_attributes.txt は不要）</dd>
              </>
            )}
          </dl>
          <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
            版の判定は推定です。誤りがあれば「変更」で直せます。
          </p>
          {revalidate && (
            <p
              role="status"
              className="mt-2 rounded border border-amber-300 bg-amber-50 px-2 py-1 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"
            >
              検証プロファイルが変わりました。品質チェックの結果は前のプロファイルのままです。{" "}
              <Link to={`/datasets/${dataset.id}/validation`} className="underline">
                品質チェックで再チェックする
              </Link>
            </p>
          )}
        </>
      )}
    </section>
  );
}

function SpecForm({
  dataset,
  onDone,
  onCancel,
}: {
  dataset: Dataset;
  onDone: (revalidationRecommended: boolean) => void;
  onCancel: () => void;
}) {
  const [version, setVersion] = useState<GtfsJpVersion>(dataset.gtfs_jp_version ?? "unknown");
  const [profile, setProfile] = useState<ValidationProfile | typeof FOLLOW_VERSION>(
    FOLLOW_VERSION,
  );
  const [target, setTarget] = useState<ExportTargetSpec>(
    dataset.export_target_spec ?? DEFAULT_EXPORT,
  );
  const [fareAttributesExempt, setFareAttributesExempt] = useState(
    dataset.fare_attributes_exempt,
  );
  const update = useUpdateDatasetSpec(dataset.id);
  const toast = useToast();

  const save = () => {
    update.mutate(
      {
        version: dataset.version,
        gtfs_jp_version: version,
        ...(profile === FOLLOW_VERSION ? {} : { validation_profile: profile }),
        export_target_spec: target,
        fare_attributes_exempt: fareAttributesExempt,
      },
      {
        onSuccess: (result) => {
          toast.showSuccess("仕様の版を変更しました");
          onDone(result.revalidation_recommended);
        },
        onError: (error) => toast.showError(error),
      },
    );
  };

  return (
    <div className="mt-2 flex flex-col gap-2 text-sm">
      <label className="flex flex-col gap-0.5">
        <span className="text-xs text-slate-500 dark:text-slate-400">取り込み元の版</span>
        <select
          value={version}
          onChange={(event) => setVersion(event.target.value as GtfsJpVersion)}
          className="rounded border border-slate-300 px-1.5 py-1 dark:border-slate-700 dark:bg-slate-900"
        >
          {(Object.keys(VERSION_LABELS) as GtfsJpVersion[]).map((value) => (
            <option key={value} value={value}>
              {VERSION_LABELS[value]}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="text-xs text-slate-500 dark:text-slate-400">検証プロファイル</span>
        <select
          value={profile}
          onChange={(event) =>
            setProfile(event.target.value as ValidationProfile | typeof FOLLOW_VERSION)
          }
          className="rounded border border-slate-300 px-1.5 py-1 dark:border-slate-700 dark:bg-slate-900"
        >
          <option value={FOLLOW_VERSION}>取り込み元の版に合わせる</option>
          {(Object.keys(PROFILE_LABELS) as ValidationProfile[]).map((value) => (
            <option key={value} value={value}>
              {PROFILE_LABELS[value]}
            </option>
          ))}
        </select>
        <span className="text-xs text-slate-500 dark:text-slate-400">
          必須の区分と検査の内容が変わります。変更後は品質チェックをやり直してください。
        </span>
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="text-xs text-slate-500 dark:text-slate-400">出力する版（既定）</span>
        <select
          value={target}
          onChange={(event) => setTarget(event.target.value as ExportTargetSpec)}
          className="rounded border border-slate-300 px-1.5 py-1 dark:border-slate-700 dark:bg-slate-900"
        >
          {(Object.keys(EXPORT_LABELS) as ExportTargetSpec[]).map((value) => (
            <option key={value} value={value}>
              {EXPORT_LABELS[value]}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-start gap-2 text-sm">
        <input
          type="checkbox"
          checked={fareAttributesExempt}
          onChange={(event) => setFareAttributesExempt(event.target.checked)}
          className="mt-1"
        />
        <span>
          複雑な運賃のみ（fare_attributes.txt は不要）
          <span className="block text-xs text-slate-500 dark:text-slate-400">
            GTFS-JP 4.0 で「本仕様では表現できない複雑な運賃のみ」の場合に選びます。
            このとき fare_attributes.txt の欠落を ERROR にしません。
          </span>
        </span>
      </label>
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-slate-300 px-2 py-1 text-xs dark:border-slate-700"
        >
          取消
        </button>
        <button
          type="button"
          onClick={save}
          disabled={update.isPending}
          className="rounded bg-sky-600 px-2 py-1 text-xs font-medium text-white hover:bg-sky-700 disabled:opacity-50"
        >
          {update.isPending ? "保存中…" : "保存"}
        </button>
      </div>
    </div>
  );
}
