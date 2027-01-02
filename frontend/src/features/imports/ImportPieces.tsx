import { useRef } from "react";
import { Link } from "react-router-dom";

import type { Job, RevisionRole } from "../../api/types";
import { Icon } from "../../components/Icon";
import { REVISION_ROLE_LABELS } from "../datasets/datasetStatus";
import { RepositoryPicker } from "./RepositoryPicker";
import { FEED_RID_LABELS, FEED_RID_ORDER, formatBytes } from "./useImport";
import type { ImportSourceState } from "./importSource";
import type {
  FeedRid,
  ImportLimits,
  ImportResult,
  Repository,
} from "./useImport";

/**
 * 取り込み画面（S-12）とウィザードで共有する部品。
 *
 * **同じ UI を 2 箇所に書かない。** 取り込み元の選び方・上限の見せ方・進行と
 * 結果の出し方は、どちらの入口でも同じでなければならない（片方だけ直すと
 * 挙動が食い違う）。
 */

// -----------------------------------------------------------------------------
export function ImportProgressPanel({
  job,
  onCancel,
  canceling = false,
  cancelDisabledReason = null,
}: {
  job: Job;
  onCancel?: () => void;
  canceling?: boolean;
  /**
   * 中止できない理由（権限が無いなど）。**ボタンは消さずに無効化する**
   * （`permissionReason` の作法）。以前は閲覧者にも押せるボタンが出て、押すと 403 だった。
   */
  cancelDisabledReason?: string | null;
}) {
  return (
    <section className="rounded border border-[var(--state-info-border)] bg-[var(--state-info-bg)] p-4">
      <div className="flex items-baseline gap-2">
        <h2 className="text-sm font-medium">取り込み中（{job.progress}%）</h2>
        {onCancel && (
          <button
            type="button"
            onClick={onCancel}
            disabled={canceling || cancelDisabledReason !== null}
            title={cancelDisabledReason ?? "取り込みを途中で止めます（データは取り込み前のまま残ります）"}
            className="ml-auto rounded border border-[var(--ui-accent)] px-2 py-0.5 text-xs hover:bg-[var(--ui-accent-soft)] disabled:opacity-50"
          >
            中止
          </button>
        )}
      </div>
      <div
        className="mt-2 h-2 overflow-hidden rounded bg-[var(--state-info-border)]"
        role="progressbar"
        aria-valuenow={job.progress}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className="h-full bg-[var(--ui-accent)] transition-all"
          style={{ width: `${job.progress}%` }}
        />
      </div>
      <p className="mt-1 text-xs text-[var(--ui-accent)]">
        {job.step ?? "準備中"}
      </p>
      <p className="mt-1 text-xs text-[var(--ui-accent)]">
        この画面を離れても取り込みは続きます（
        <Link to="/jobs" className="underline">
          処理一覧
        </Link>
        で追えます）。
      </p>
    </section>
  );
}

// -----------------------------------------------------------------------------
export function ImportFailurePanel({ job }: { job: Job }) {
  return (
    <section className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] p-4 text-sm">
      <h2 className="font-medium text-[var(--state-error-text)]">
        取り込みに失敗しました
      </h2>
      <p className="mt-1 text-[var(--state-error-text)]">
        {job.error_message ?? "原因を特定できませんでした。"}
      </p>
      {job.error_code && (
        <p className="mt-0.5 text-xs text-[var(--state-error-text)]">
          コード: {job.error_code}
        </p>
      )}
      <p className="mt-2 text-xs text-[var(--state-error-text)]">
        取り込みは途中まで反映されていません。原因を直して再実行してください。
      </p>
    </section>
  );
}

// -----------------------------------------------------------------------------
/**
 * 取り込み結果（UI 設計 13-1）。
 *
 * **版の判定を必ず出す。** 推定なので、誤っていれば直せることも書く
 * （設計書 G-1 / A-5-6）。
 */
export function ImportResultPanel({
  datasetId,
  result,
}: {
  datasetId: number;
  result: ImportResult;
}) {
  return (
    <section className="rounded border border-[var(--state-success-border)] bg-[var(--state-success-bg)] p-4 text-sm">
      <h2 className="inline-flex items-center gap-1.5 font-medium text-[var(--state-success-text)]">
        <Icon name="check" size={16} />
        取り込みが完了しました（{result.duration_s.toFixed(1)} 秒）
      </h2>
      <dl className="mt-2 grid gap-x-4 gap-y-1 text-[var(--state-success-text)] sm:grid-cols-[8rem_1fr]">
        <dt className="text-xs text-[var(--state-success-text)]">
          版の判定
        </dt>
        <dd>
          {result.gtfs_jp_version ?? "不明"}
          {result.version_reason ? `（${result.version_reason}）` : ""}
          {!result.version_confident && (
            <span className="ml-1 text-[var(--state-warning-text)]">
              確度が低い判定です。Dataset の概要画面の「仕様の版」で直せます。
            </span>
          )}
        </dd>
        <dt className="text-xs text-[var(--state-success-text)]">
          取り込み量
        </dt>
        <dd className="tabular-nums">
          {result.file_count} ファイル / 合計{" "}
          {result.total_rows.toLocaleString()} 行
          {result.row_counts.stop_times
            ? `（stop_times ${result.row_counts.stop_times.toLocaleString()} 行）`
            : ""}
        </dd>
        <dt className="text-xs text-[var(--state-success-text)]">
          品質チェック
        </dt>
        <dd>
          <span
            className={`inline-flex items-center gap-1 ${
              result.error_count > 0 ? "text-[var(--state-error-text)]" : "state-muted"
            }`}
          >
            <Icon name="alertCircle" size={14} />
            ERROR {result.error_count.toLocaleString()}
          </span>{" "}
          <span
            className={`inline-flex items-center gap-1 ${
              result.warning_count > 0
                ? "text-[var(--state-warning-text)]"
                : "state-muted"
            }`}
          >
            <Icon name="alertTriangle" size={14} />
            WARNING {result.warning_count.toLocaleString()}
          </span>
        </dd>
        {result.unknown_files.length > 0 && (
          <>
            <dt className="text-xs text-[var(--state-success-text)]">
              未知のファイル
            </dt>
            {/* **捨てていないことを伝える。** Export で復元する（要件28） */}
            <dd>
              {result.unknown_files.join(", ")}
              <span className="block text-xs">
                仕様に無いファイルですが、原本として保持し Export で復元します。
              </span>
            </dd>
          </>
        )}
      </dl>
      <div className="mt-3 flex flex-wrap gap-2">
        <Link
          to={`/datasets/${datasetId}/validation`}
          className="rounded border border-[var(--state-success-border)] px-2 py-1 text-xs hover:bg-[var(--state-success-bg)]"
        >
          品質チェックを見る
        </Link>
        <Link
          to={`/datasets/${datasetId}`}
          className="rounded bg-emerald-700 px-2 py-1 text-xs font-medium text-white hover:bg-emerald-800"
        >
          Dataset へ
        </Link>
      </div>
    </section>
  );
}

// -----------------------------------------------------------------------------
/**
 * 取り込み元の選択（UI 設計 13-1）。
 *
 * **投げる前に上限を見せる。** 512MB 超の ZIP を送ってから 413 で弾かれるのは
 * 待ち時間の無駄である。
 */
export function ImportSourceForm({
  state,
  onChange,
  limits,
  repository,
  repositoryReason,
  disabled = false,
}: {
  state: ImportSourceState;
  onChange: (next: ImportSourceState) => void;
  limits: ImportLimits | undefined;
  repository: Repository | null;
  /** `lib/permissionReason.ts` と同じ形。`null` なら選択できる。 */
  repositoryReason: string | null;
  disabled?: boolean;
}) {
  const fileInput = useRef<HTMLInputElement>(null);
  const dragging = useRef(false);

  const maxSize = limits?.max_upload_size ?? 0;
  const tooLarge =
    state.file !== null && maxSize > 0 && state.file.size > maxSize;
  const wrongType =
    state.file !== null &&
    !state.file.name.toLowerCase().endsWith(".zip") &&
    state.file.type !== "application/zip";

  const pickFile = (picked: File | null) => {
    onChange({ ...state, source: "upload", file: picked });
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <fieldset disabled={disabled} className="contents">
        <legend className="text-xs font-semibold text-[var(--ui-text-muted)]">
          取り込み元
        </legend>
        <div className="flex min-h-0 flex-1 flex-col">
        <div className="mt-1 flex flex-wrap gap-4 text-sm">
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name="import-source"
              checked={state.source === "upload"}
              onChange={() => onChange({ ...state, source: "upload" })}
            />
            ファイルをアップロード
          </label>
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name="import-source"
              checked={state.source === "url"}
              onChange={() => onChange({ ...state, source: "url" })}
            />
            URL から取得
          </label>
          <label
            className={`flex items-center gap-1.5 ${repositoryReason !== null ? "text-[var(--ui-disabled-text)]" : ""}`}
            title={repositoryReason ?? repository?.label}
          >
            <input
              type="radio"
              name="import-source"
              checked={state.source === "repository"}
              disabled={repositoryReason !== null}
              onChange={() => onChange({ ...state, source: "repository" })}
            />
            リポジトリ
            {repository?.feed_count != null && (
              <span className="text-xs text-[var(--ui-text-muted)]">
                （{repository.feed_count.toLocaleString()} フィード）
              </span>
            )}
          </label>
        </div>

        {state.source === "repository" && repository !== null && repositoryReason === null && (
          <>
            <RepositoryPicker
              repository={repository}
              selected={state.feed}
              onSelect={(feed) => onChange({ ...state, feed })}
            />
            <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
              取り込み元は
              {repository.catalog_url ? (
                <a
                  href={repository.catalog_url}
                  target="_blank"
                  rel="noreferrer"
                  className="mx-1 underline"
                >
                  GTFS データリポジトリ
                </a>
              ) : (
                "GTFS データリポジトリ"
              )}
              です。各フィードのライセンスに従って利用してください。
            </p>

            {/* **現在以外の版も取り込める。** gtfs-data.jp は過去 3 回・
                予告 3 回ぶんの版を rid で選べる。改正前後を別 Dataset として
                取り込み、改正差分で比べたいときに使う */}
            <label className="mt-3 block text-sm">
              取得する版
              <select
                value={state.rid}
                onChange={(event) =>
                  onChange({ ...state, rid: event.target.value as FeedRid })
                }
                className="mt-0.5 block w-48 rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
              >
                {FEED_RID_ORDER.map((value) => (
                  <option key={value} value={value}>
                    {FEED_RID_LABELS[value]}
                  </option>
                ))}
              </select>
              <span className="mt-0.5 block text-xs text-[var(--ui-text-muted)]">
                現在以外を選ぶと、有効期間などの情報はこの画面には出ません
                （リポジトリ側が「現在の版」の情報しか返さないため）。
              </span>
            </label>

            {/* **改正サイクルの中での位置づけ（任意）。** 同じ Project 内に
                複数 Dataset があるとき、どれが今の改正の前後かを一目で
                分けられるようにするラベルで、挙動には影響しない */}
            <label className="mt-3 block text-sm">
              改正ロール（任意）
              <select
                value={state.revisionRole ?? ""}
                onChange={(event) =>
                  onChange({
                    ...state,
                    revisionRole: (event.target.value ||
                      null) as RevisionRole | null,
                  })
                }
                className="mt-0.5 block w-48 rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
              >
                <option value="">未設定</option>
                {Object.entries(REVISION_ROLE_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
              <span className="mt-0.5 block text-xs text-[var(--ui-text-muted)]">
                現行 / 改正前 / 改正後を分けておくと、後で見分けやすくなります。
              </span>
            </label>
          </>
        )}

        {state.source === "upload" && (
          <div className="mt-3 flex flex-1 flex-col">
            <button
              type="button"
              onClick={() => fileInput.current?.click()}
              onDragOver={(event) => {
                event.preventDefault();
                dragging.current = true;
              }}
              onDragLeave={() => {
                dragging.current = false;
              }}
              onDrop={(event) => {
                event.preventDefault();
                dragging.current = false;
                pickFile(event.dataTransfer.files[0] ?? null);
              }}
              className="dropzone"
            >
              <Icon name="upload" size={28} className="text-[var(--ui-accent)]" />
              {state.file === null ? (
                <>
                  <span className="text-sm font-medium">
                    ZIP ファイルをここにドロップ、またはクリックして選択
                  </span>
                  <span className="text-xs text-[var(--ui-text-muted)]">
                    GTFS ZIP（.zip）
                    {maxSize > 0 ? ` / 上限 ${formatBytes(maxSize)}` : ""}
                  </span>
                </>
              ) : (
                <>
                  <span className="font-medium">{state.file.name}</span>
                  <span className="text-xs text-[var(--ui-text-muted)]">
                    {formatBytes(state.file.size)}
                  </span>
                </>
              )}
            </button>
            <input
              ref={fileInput}
              type="file"
              accept=".zip,application/zip"
              className="hidden"
              onChange={(event) => pickFile(event.target.files?.[0] ?? null)}
            />

            {tooLarge && (
              <p className="mt-1 inline-flex items-center gap-1 text-xs text-[var(--state-error-text)]">
                <Icon name="alertCircle" size={14} />
                ファイルが大きすぎます（上限 {formatBytes(maxSize)}）。
              </p>
            )}
            {wrongType && (
              <p className="mt-1 inline-flex items-center gap-1 text-xs text-[var(--state-warning-text)]">
                <Icon name="alertTriangle" size={14} />
                ZIP ファイルではないようです。拡張子と中身を確認してください。
              </p>
            )}
          </div>
        )}

        {state.source === "url" && (
          <div className="mt-3">
            <label className="block text-sm">
              ZIP の URL
              <input
                type="url"
                value={state.url}
                onChange={(event) =>
                  onChange({ ...state, url: event.target.value })
                }
                placeholder="https://example.com/gtfs.zip"
                className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
              />
            </label>
            <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
              内部アドレス（プライベート
              IP・localhost）は安全のため拒否されます。 取得のタイムアウトは{" "}
              {limits?.download_timeout ?? 300} 秒です。
            </p>
          </div>
        )}
        </div>
      </fieldset>

      <p className="mt-3 text-xs text-[var(--ui-text-muted)]">
        {limits
          ? `上限: ファイル ${formatBytes(limits.max_upload_size)} / 展開後 ${formatBytes(
              limits.max_extracted_size,
            )} / ファイル数 ${limits.max_entries} / 圧縮比 ${limits.max_compression_ratio}倍`
          : "上限を確認中…"}
      </p>
    </div>
  );
}
