import { useEffect, useState } from "react";

import { ApiError } from "../../api/client";
import { QueryError } from "../../components/QueryError";
import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { disabledReason } from "../../lib/permissionReason";
import type { AgencyProfile, AgencyProfileFields } from "./useProjects";
import { useAgencyProfile, useSaveAgencyProfile } from "./useProjects";

/**
 * 事業者情報（設計書 E-10 / UI 設計 3章）。
 *
 * **同じ会社の情報を 1 つのフィードの中で最大 4 回打つ**ことになる
 * （`agency` / `feed_info` / `attributions` / `jp_agency_info`）。ダイヤ改正で
 * Dataset を作り直せばまた同じ回数打つ。ここに 1 度入れておけば、以後の
 * 「+ 新規」の初期値として出る。
 *
 * **既にある行は書き換えない。** ここを直しても過去の Dataset は変わらない。
 * そう書いておかないと「会社概要を直せば全部直る」と受け取られ、公開済みの
 * フィードが直っているつもりの状態を作る。画面に明示する。
 */

interface Field {
  name: keyof AgencyProfileFields;
  label: string;
  hint?: string;
  placeholder?: string;
  wide?: boolean;
}

/** 第4.0版で使う項目。 */
const CORE: Field[] = [
  {
    name: "agency_name",
    label: "事業者名",
    hint: "agency.txt / feed_info.txt / attributions.txt に入ります",
  },
  {
    name: "agency_id",
    label: "事業者 ID（法人番号）",
    hint: "13 桁の法人番号を使う慣行があります。機械では採番できない値です",
    placeholder: "7230001002032",
  },
  { name: "agency_url", label: "事業者 URL", placeholder: "https://", wide: true },
  { name: "agency_phone", label: "電話番号" },
  { name: "agency_email", label: "メール" },
  { name: "agency_fare_url", label: "運賃情報 URL", placeholder: "https://", wide: true },
];

/** 公開者が事業者と違う場合だけ入れる項目。 */
const PUBLISHER: Field[] = [
  { name: "publisher_name", label: "提供者名", hint: "空なら事業者名を使います" },
  {
    name: "publisher_url",
    label: "提供者 URL",
    hint: "空なら事業者 URL を使います",
    placeholder: "https://",
  },
];

/** 旧版（第3版まで）で出力する場合に使う項目。 */
const LEGACY: Field[] = [
  { name: "official_name", label: "正式名称", hint: "空なら事業者名を使います" },
  { name: "zip_number", label: "郵便番号", placeholder: "9308510" },
  { name: "address", label: "住所", wide: true },
  { name: "president_pos", label: "代表者肩書", placeholder: "代表取締役" },
  { name: "president_name", label: "代表者名" },
];

const EMPTY: AgencyProfileFields = {
  agency_id: null,
  agency_name: null,
  agency_url: null,
  agency_phone: null,
  agency_email: null,
  agency_fare_url: null,
  publisher_name: null,
  publisher_url: null,
  official_name: null,
  zip_number: null,
  address: null,
  president_pos: null,
  president_name: null,
};

function toFields(profile: AgencyProfile | undefined): AgencyProfileFields {
  if (!profile) return EMPTY;
  const { project_id, configured, version, updated_at, ...fields } = profile;
  void project_id;
  void configured;
  void version;
  void updated_at;
  return fields;
}

export function AgencyProfileCard({
  projectId,
  canEdit,
}: {
  projectId: number;
  /**
   * この Project の中で `edit_gtfs` を持つか。**呼び出し元から渡す。**
   * グローバルな `usePermission()` はシステム管理者かどうかしか見ておらず、
   * Project 内ロール（owner/editor）を反映しない（設計書 E-11）。
   */
  canEdit: boolean;
}) {
  const reason = disabledReason("edit_gtfs", canEdit);
  const toast = useToast();

  const query = useAgencyProfile(projectId);
  const save = useSaveAgencyProfile(projectId);

  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<AgencyProfileFields>(EMPTY);
  const [errors, setErrors] = useState<Record<string, string>>({});

  // 取得できたら編集用の状態へ写す（保存するまでサーバへ送らない）
  useEffect(() => {
    setValues(toFields(query.data));
  }, [query.data]);

  if (query.isError) {
    return (
      <QueryError
        message="事業者情報を取得できませんでした。"
        error={query.error}
        onRetry={() => void query.refetch()}
        compact
      />
    );
  }

  const profile = query.data;
  const configured = profile?.configured ?? false;
  const summary = profile?.agency_name ?? null;

  const change = (name: keyof AgencyProfileFields, value: string) => {
    setValues((previous) => ({ ...previous, [name]: value === "" ? null : value }));
  };

  const submit = () => {
    setErrors({});
    save.mutate(
      { ...values, version: configured ? (profile?.version ?? 0) : null },
      {
        onSuccess: () => {
          toast.showSuccess("事業者情報を保存しました", "以後の「+ 新規」の初期値になります");
          setOpen(false);
        },
        onError: (error) => {
          const fields = fieldErrorMap(error);
          if (Object.keys(fields).length > 0) setErrors(fields);
          else toast.showError(error);
        },
      },
    );
  };

  return (
    <section className="rounded border border-slate-200 dark:border-slate-800">
      <div className="flex flex-wrap items-center gap-2 px-4 py-2">
        <h2 className="text-sm font-semibold">事業者情報</h2>
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {configured
            ? `${summary ?? "（名称なし）"} — 新規作成の初期値に使います`
            : "未設定。入れておくと agency / feed_info / attributions の入力が省けます"}
        </span>
        <button
          type="button"
          onClick={() => setOpen((previous) => !previous)}
          className="ml-auto rounded border border-slate-300 px-2 py-1 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          {open ? "閉じる" : configured ? "編集" : "入力する"}
        </button>
      </div>

      {open && (
        <div className="space-y-3 border-t border-slate-200 px-4 py-3 dark:border-slate-800">
          {/* **繋がっていないことを明示する。** ここを直しても既存の Dataset は
              変わらない（設計書 E-10）。誤解すると直したつもりの状態を作る */}
          <p className="rounded border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-200">
            ここに入れた値は、以後の「+ 新規」の入力欄に初期値として入ります。
            <strong className="mx-1">既にある Dataset の行は変わりません</strong>
            （値の正はそれぞれの Dataset にあります）。
          </p>

          <FieldGrid
            fields={CORE}
            values={values}
            errors={errors}
            disabled={!canEdit}
            onChange={change}
          />

          <details className="rounded border border-slate-200 px-3 py-2 dark:border-slate-800">
            <summary className="cursor-pointer text-xs text-slate-600 dark:text-slate-300">
              提供者が事業者と違う場合（自治体が公開する等）
            </summary>
            <div className="mt-2">
              <FieldGrid
                fields={PUBLISHER}
                values={values}
                errors={errors}
                disabled={!canEdit}
                onChange={change}
              />
            </div>
          </details>

          <details className="rounded border border-slate-200 px-3 py-2 dark:border-slate-800">
            <summary className="cursor-pointer text-xs text-slate-600 dark:text-slate-300">
              旧版（第3版まで）で出力する場合（agency_jp.txt の項目）
            </summary>
            <div className="mt-2">
              <FieldGrid
                fields={LEGACY}
                values={values}
                errors={errors}
                disabled={!canEdit}
                onChange={change}
              />
            </div>
          </details>

          {save.isError && !Object.keys(errors).length && (
            <p className="text-xs text-rose-700 dark:text-rose-400">
              {ApiError.is(save.error)
                ? describeError(save.error).message
                : "保存できませんでした。"}
            </p>
          )}

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={submit}
              disabled={!canEdit || save.isPending}
              title={reason ?? undefined}
              className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
            >
              {save.isPending ? "保存中…" : "保存"}
            </button>
            <button
              type="button"
              onClick={() => {
                setValues(toFields(query.data));
                setErrors({});
                setOpen(false);
              }}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 dark:border-slate-600 dark:hover:bg-slate-800"
            >
              取消
            </button>
            {reason && <span className="text-xs text-slate-500 dark:text-slate-400">{reason}</span>}
          </div>
        </div>
      )}
    </section>
  );
}

function FieldGrid({
  fields,
  values,
  errors,
  disabled,
  onChange,
}: {
  fields: Field[];
  values: AgencyProfileFields;
  errors: Record<string, string>;
  disabled: boolean;
  onChange: (name: keyof AgencyProfileFields, value: string) => void;
}) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {fields.map((field) => (
        <label key={field.name} className={`block text-xs ${field.wide ? "sm:col-span-2" : ""}`}>
          <span className="text-slate-600 dark:text-slate-300">{field.label}</span>
          <input
            value={values[field.name] ?? ""}
            onChange={(event) => onChange(field.name, event.target.value)}
            disabled={disabled}
            placeholder={field.placeholder}
            className={`mt-0.5 w-full rounded border px-2 py-1 text-sm disabled:opacity-60 dark:bg-slate-900 ${
              errors[field.name]
                ? "border-rose-400 dark:border-rose-600"
                : "border-slate-300 dark:border-slate-700"
            }`}
          />
          {errors[field.name] ? (
            <span className="text-[11px] text-rose-700 dark:text-rose-400">
              {errors[field.name]}
            </span>
          ) : (
            field.hint && (
              <span className="text-[11px] text-slate-500 dark:text-slate-400">{field.hint}</span>
            )
          )}
        </label>
      ))}
    </div>
  );
}
