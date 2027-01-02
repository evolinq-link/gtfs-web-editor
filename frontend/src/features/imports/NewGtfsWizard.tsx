import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { ApiError } from "../../api/client";
import { Icon } from "../../components/Icon";
import { BlockSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { usePermission } from "../auth/useAuth";
import { useCreateDataset } from "../datasets/useDatasets";
import { useCreateProject, useProjects, useSoloFreeProject } from "../projects/useProjects";
import { RUNNING_STATUSES } from "../jobs/useJobs";
import {
  ImportFailurePanel,
  ImportProgressPanel,
  ImportResultPanel,
  ImportSourceForm,
} from "./ImportPieces";
import { emptyImportSource, isSourceReady } from "./importSource";
import type { ImportSourceState } from "./importSource";
import {
  importResultOf,
  useImportLimits,
  useJob,
  useRepositories,
  useRepositoryImport,
  useUploadImport,
  useUrlImport,
} from "./useImport";

/**
 * 新規 GTFS 追加ウィザード（S-02 / S-03 / S-12 をつなぐ導線）。
 *
 * **1 本の流れにする。** 「プロジェクトを作る → Dataset を作る → 取り込む」は
 * 3 画面にまたがっており、初めて使うときに順番を自力で見つける必要があった。
 *
 * 設計上の判断を 2 つ記録しておく。
 *
 *   1. **器は先に作る。** ②で Dataset を作った時点でサーバに行が残る。
 *      「完了まで何も作らない」方式にすると、③の取り込みが非同期なので
 *      ウィザードを閉じられなくなる（Job の完了を待つ画面に縛られる）。
 *      途中でやめても後から取り込み直せる
 *   2. **④は結果を出してから離れる。** 版の判定は推定なので、黙って
 *      Dataset 画面へ飛ばさず、判定と Validation 件数を見せる（設計書 G-1）
 */

type Step = 1 | 2 | 3 | 4;

const STEP_LABELS: Record<Step, string> = {
  1: "プロジェクト",
  2: "Dataset",
  3: "取り込み元（省略可）",
  4: "取り込みと結果",
};

export function NewGtfsWizard() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const toast = useToast();
  const canManageProjects = usePermission("manage_projects");

  const [step, setStep] = useState<Step>(1);

  // --- ① プロジェクト -------------------------------------------------------
  const projects = useProjects({ pageSize: 100 });
  const createProject = useCreateProject();
  const preselected = searchParams.get("project");
  const [projectMode, setProjectMode] = useState<"existing" | "new">(
    preselected ? "existing" : "new",
  );
  const [projectId, setProjectId] = useState<number | null>(
    preselected ? Number(preselected) : null,
  );
  const [projectName, setProjectName] = useState("");
  const [projectDescription, setProjectDescription] = useState("");

  // プロジェクトが 1 件も無ければ「新しく作る」しか選べない
  const hasProjects = (projects.data?.items.length ?? 0) > 0;
  useEffect(() => {
    if (!projects.isPending && !hasProjects) setProjectMode("new");
  }, [projects.isPending, hasProjects]);

  // **作れない人に「新しく作る」を選ばせた状態で始めない。** プロジェクトの作成は
  // システム管理者だけなので、それ以外の人は既存のプロジェクトから選ぶ。候補が
  // 1 つならそれを選んでおく（以前は押せない「新しく作る」が選ばれたまま始まり、
  // 自分で切り替えないと先へ進めなかった）。
  const onlyProjectId =
    projects.data?.items.length === 1 ? (projects.data.items[0]?.id ?? null) : null;
  useEffect(() => {
    if (projects.isPending || !hasProjects || canManageProjects) return;
    setProjectMode("existing");
    if (onlyProjectId !== null) setProjectId((current) => current ?? onlyProjectId);
  }, [projects.isPending, hasProjects, canManageProjects, onlyProjectId]);

  // **Free プランの 1 人利用者には①を見せない。** 選べる Project は
  // どのみち 1 つしか無いので、自動で選んで②から始める（設計書 E-11）。
  // **その Project で Dataset を作る権限が無ければ自動で進めない。**
  // 招待された viewer/editor（`manage_datasets` を持たない）は、①の
  // 「権限がありません」の案内を経ないまま②へ送ってはならない
  // （①を飛ばすのは利便性のためであり、権限チェックを飛ばすためではない）。
  const solo = useSoloFreeProject();
  const canCreateInSoloProject =
    canManageProjects || (solo.project?.permissions.manage_datasets ?? false);
  useEffect(() => {
    if (solo.project && canCreateInSoloProject && step === 1) {
      setProjectId(solo.project.id);
      setProjectMode("existing");
      setStep(2);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [solo.project, canCreateInSoloProject]);

  // --- ② Dataset ------------------------------------------------------------
  const createDataset = useCreateDataset();
  const [datasetName, setDatasetName] = useState("");
  const [datasetDescription, setDatasetDescription] = useState("");
  /** 作成済みの Dataset。**作り直さない**ため保持する。 */
  const [createdDatasetId, setCreatedDatasetId] = useState<number | null>(null);

  // --- ③ 取り込み元 ---------------------------------------------------------
  const limits = useImportLimits();
  const repositories = useRepositories();
  const repository = repositories.data?.items[0] ?? null;
  // **「読み込み中」と「使えない」を区別する。** どちらも `repository === null`
  // になりうるが、見た目が同じだと「たまに選べない」の原因（読み込み中に
  // 到達しただけ）と「本当に使えない」の区別が利用者にも運用側にも付かない
  const repositoryReason = repositories.isPending
    ? "読み込み中…"
    : repositories.isError
      ? "リポジトリの情報を取得できませんでした。時間をおいて再度お試しください。"
      : repository === null
        ? "リポジトリからの取り込みは無効化されています"
        : !repository.available
          ? (repository.reason ?? "リポジトリからの取り込みは利用できません。")
          : null;
  const [source, setSource] = useState<ImportSourceState>(emptyImportSource);

  // --- ④ 実行 ---------------------------------------------------------------
  const upload = useUploadImport(createdDatasetId ?? 0);
  const fromUrl = useUrlImport(createdDatasetId ?? 0);
  const fromRepository = useRepositoryImport(createdDatasetId ?? 0);
  const [jobId, setJobId] = useState<number | null>(null);
  const job = useJob(jobId);
  const running =
    job.data !== undefined && RUNNING_STATUSES.has(job.data.status);
  const result = importResultOf(job.data);
  const sending =
    upload.isPending || fromUrl.isPending || fromRepository.isPending;

  const selectedProject = projects.data?.items.find(
    (item) => item.id === projectId,
  );
  const projectLabel = projectMode === "new" ? projectName : (selectedProject?.name ?? "");

  // **Project ごとの実効権限を見る。** グローバルな `usePermission()` は
  // システム管理者かどうかしか見ておらず、Project 内ロール（owner 等）を
  // 反映しない（設計書 E-11）。`canManageProjects` はシステム管理者だけが
  // 持つので、その場合は選んだ/作った Project がどれでも常に許可される。
  const canCreateDatasetHere =
    projectMode === "new" || canManageProjects || (selectedProject?.permissions.manage_datasets ?? false);
  const canImportHere =
    projectMode === "new" || canManageProjects || (selectedProject?.permissions.import ?? false);

  // **誰もどの Project でも Dataset を作れない場合だけ、丸ごとブロックする。**
  // Project が 1 つも無く、新規 Project も作れない(admin ではない)なら
  // この先へ進んでも行き止まりになる。
  if (projects.isPending) {
    return (
      <div className="mx-auto max-w-3xl space-y-4">
        <BlockSkeleton lines={6} label="プロジェクトを読み込み中…" />
      </div>
    );
  }

  if (!projects.isPending && !hasProjects && !canManageProjects) {
    return (
      <div className="space-y-2">
        <p className="text-sm text-[var(--ui-text-muted)]">
          所属している Project がありません。Dataset を作成するには、まず
          いずれかの Project のメンバーに追加してもらうか、admin に
          Project を作ってもらってください。
        </p>
        <Link
          to="/"
          className="text-sm text-[var(--ui-accent)] hover:underline"
        >
          ダッシュボードへ
        </Link>
      </div>
    );
  }

  /** ①→② プロジェクトを確定する（新規なら作る）。 */
  const commitProject = () => {
    if (projectMode === "existing") {
      if (projectId === null) return;
      setStep(2);
      return;
    }
    createProject.mutate(
      { name: projectName.trim(), description: projectDescription || null },
      {
        onSuccess: (project) => {
          setProjectId(project.id);
          // 作成済みなので、戻ってきたときは既存として扱う
          setProjectMode("existing");
          setStep(2);
        },
        onError: (error) => toast.showError(error),
      },
    );
  };

  /** ②→③ Dataset を作る（1 度だけ）。 */
  const commitDataset = () => {
    if (createdDatasetId !== null) {
      setStep(3);
      return;
    }
    if (projectId === null || datasetName.trim() === "") return;

    createDataset.mutate(
      {
        project_id: projectId,
        name: datasetName.trim(),
        description: datasetDescription || null,
      },
      {
        onSuccess: (dataset) => {
          setCreatedDatasetId(dataset.id);
          setStep(3);
        },
        onError: (error) => toast.showError(error),
      },
    );
  };

  /** ③→④ 取り込みを開始する。 */
  const startImport = () => {
    if (createdDatasetId === null) return;
    setStep(4);

    const onSuccess = (accepted: { job_id: number }) =>
      setJobId(accepted.job_id);
    const onError = (error: unknown) => toast.showError(error);

    if (source.source === "upload" && source.file !== null) {
      upload.mutate(
        { file: source.file, replace: true },
        { onSuccess, onError },
      );
    } else if (source.source === "url") {
      fromUrl.mutate(
        { url: source.url.trim(), replace: true },
        { onSuccess, onError },
      );
    } else if (
      source.source === "repository" &&
      source.feed !== null &&
      repository !== null
    ) {
      fromRepository.mutate(
        {
          repository: repository.name,
          organization_id: source.feed.organization_id,
          feed_id: source.feed.feed_id,
          replace: true,
          revision_role: source.revisionRole,
          rid: source.rid,
        },
        { onSuccess, onError },
      );
    }
  };

  const projectErrors = fieldErrorMap(createProject.error);
  const datasetErrors = fieldErrorMap(createDataset.error);

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <header>
        <h1 className="text-lg font-semibold">GTFS を追加</h1>
        <p className="text-sm text-[var(--ui-text-muted)]">
          プロジェクトと Dataset を作ります。既存の GTFS
          ファイルを取り込むことも、
          <strong>ファイルを使わず空の Dataset から作り始める</strong>
          こともできます。
        </p>
      </header>

      {/* --- 進行の目印 ---------------------------------------------------- */}
      <ol className="flex flex-wrap gap-2 text-xs">
        {([1, 2, 3, 4] as Step[]).map((item) => (
          <li
            key={item}
            aria-current={step === item ? "step" : undefined}
            className={`rounded border px-2 py-1 ${
              step === item
                ? "border-[var(--ui-accent)] bg-[var(--ui-accent)] font-medium text-white"
                : step > item
                  ? "border-[var(--state-success-border)] bg-[var(--state-success-bg)] text-[var(--state-success-text)]"
                  : "border-[var(--ui-border)] text-[var(--ui-text-muted)]"
            }`}
          >
            {step > item && (
              <Icon name="check" size={14} className="mr-1 inline align-[-2px]" />
            )}
            {step > item ? "" : `${item}. `}
            {STEP_LABELS[item]}
          </li>
        ))}
      </ol>

      {/* --- ① プロジェクト ------------------------------------------------ */}
      {step === 1 && (
        <section className="space-y-3 rounded border border-[var(--ui-border)] p-4">
          <h2 className="text-sm font-medium">どのプロジェクトに入れますか</h2>

          {hasProjects && (
            <label className="flex items-start gap-2 text-sm">
              <input
                type="radio"
                name="project-mode"
                checked={projectMode === "existing"}
                onChange={() => setProjectMode("existing")}
                className="mt-1"
              />
              <span className="flex-1">
                既存のプロジェクトを使う
                <select
                  value={projectId ?? ""}
                  onChange={(event) => {
                    setProjectMode("existing");
                    setProjectId(
                      event.target.value ? Number(event.target.value) : null,
                    );
                  }}
                  className="mt-1 block w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
                >
                  <option value="">選択してください</option>
                  {(projects.data?.items ?? []).map((project) => (
                    <option key={project.id} value={project.id}>
                      {project.name}
                    </option>
                  ))}
                </select>
              </span>
            </label>
          )}

          <label className="flex items-start gap-2 text-sm">
            <input
              type="radio"
              name="project-mode"
              checked={projectMode === "new"}
              disabled={!canManageProjects}
              onChange={() => setProjectMode("new")}
              className="mt-1"
            />
            <span className="flex-1">
              新しいプロジェクトを作る
              {!canManageProjects && (
                <span className="ml-1 text-xs text-[var(--ui-text-muted)]">
                  （システム管理者のみ）
                </span>
              )}
              {projectMode === "new" && (
                <span className="mt-1 block space-y-2">
                  <input
                    type="text"
                    value={projectName}
                    onChange={(event) => setProjectName(event.target.value)}
                    placeholder="事業者名・案件名（例: 富山地鉄バス）"
                    className="block w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
                  />
                  {projectErrors.name && (
                    <span className="block text-xs text-[var(--state-error-text)]">
                      {projectErrors.name}
                    </span>
                  )}
                  <textarea
                    rows={2}
                    value={projectDescription}
                    onChange={(event) =>
                      setProjectDescription(event.target.value)
                    }
                    placeholder="説明（任意）"
                    className="block w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
                  />
                </span>
              )}
            </span>
          </label>

          {!hasProjects && !projects.isPending && (
            <p className="text-xs text-[var(--ui-text-muted)]">
              プロジェクトがまだありません。事業者や案件ごとに 1 つ作ります。
            </p>
          )}

          {projectMode === "existing" &&
            projectId !== null &&
            !canCreateDatasetHere && (
              <p className="text-xs text-[var(--state-error-text)]">
                このプロジェクトで Dataset を作成する権限がありません。
                プロジェクトの管理者に依頼してください。
              </p>
            )}

          <Footer
            onBack={() => void navigate("/")}
            backLabel="やめる"
            onNext={commitProject}
            nextLabel={projectMode === "new" ? "作成して次へ" : "次へ"}
            busy={createProject.isPending}
            disabled={
              projectMode === "existing"
                ? projectId === null || !canCreateDatasetHere
                : projectName.trim() === ""
            }
          />
        </section>
      )}

      {/* --- ② Dataset ----------------------------------------------------- */}
      {step === 2 && (
        <section className="space-y-3 rounded border border-[var(--ui-border)] p-4">
          <h2 className="text-sm font-medium">
            「{projectLabel}」に作る Dataset
          </h2>
          <p className="text-xs text-[var(--ui-text-muted)]">
            ダイヤ改正や提出回ごとに 1
            つ作ります（同じプロジェクト内では重複できません）。
          </p>

          <label className="block text-sm">
            名称 <span className="text-[var(--state-error-text)]">*</span>
            <input
              type="text"
              value={datasetName}
              onChange={(event) => setDatasetName(event.target.value)}
              disabled={createdDatasetId !== null}
              placeholder="R8.4.1 ダイヤ改正"
              className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm disabled:opacity-60 bg-[var(--ui-surface)]"
            />
          </label>
          {datasetErrors.name && (
            <p className="text-xs text-[var(--state-error-text)]">
              {datasetErrors.name}
            </p>
          )}
          {ApiError.is(createDataset.error) &&
            createDataset.error.status === 409 && (
              <p className="text-xs text-[var(--state-error-text)]">
                {describeError(createDataset.error).message}
              </p>
            )}

          <label className="block text-sm">
            説明
            <textarea
              rows={2}
              value={datasetDescription}
              onChange={(event) => setDatasetDescription(event.target.value)}
              disabled={createdDatasetId !== null}
              className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm disabled:opacity-60 bg-[var(--ui-surface)]"
            />
          </label>

          {createdDatasetId !== null && (
            <p className="rounded border border-[var(--state-success-border)] bg-[var(--state-success-bg)] px-3 py-2 text-xs text-[var(--state-success-text)]">
              この Dataset は作成済みです（#{createdDatasetId}
              ）。名称の変更は概要画面から行えます。
            </p>
          )}

          {/* **①を経由しない道（Free 1 人利用者の自動スキップ）でも、ここで
              もう一度確認する。** ①の権限チェックだけに頼ると、②へ到達する
              経路が増えたときにまた抜け穴になる */}
          {createdDatasetId === null && !canCreateDatasetHere && (
            <p className="text-xs text-[var(--state-error-text)]">
              このプロジェクトで Dataset を作成する権限がありません。
              プロジェクトの管理者に依頼してください。
            </p>
          )}

          <Footer
            onBack={() => setStep(1)}
            onNext={commitDataset}
            nextLabel={createdDatasetId === null ? "作成して次へ" : "次へ"}
            busy={createDataset.isPending}
            disabled={
              createdDatasetId === null &&
              (datasetName.trim() === "" || !canCreateDatasetHere)
            }
          />
        </section>
      )}

      {/* --- ③ 取り込み元 -------------------------------------------------- */}
      {step === 3 && (
        <section className="space-y-3 rounded border border-[var(--ui-border)] p-4">
          <h2 className="text-sm font-medium">GTFS の取り込み元</h2>
          <ImportSourceForm
            state={source}
            onChange={setSource}
            limits={limits.data}
            repository={repository}
            repositoryReason={repositoryReason}
            disabled={!canImportHere}
          />
          {!canImportHere && (
            <p className="text-xs text-[var(--ui-text-muted)]">
              取り込みの権限がありません（Project の編集者以上が必要です）。Dataset
              は作成済みなので、 権限のある人が後から取り込めます。
            </p>
          )}

          {/* **取り込みは必須ではない。** ②の時点で Dataset は既にサーバにある
              （空の器）ので、ここで止めても後からいつでも表編集や取り込みができる。
              その道を隠さない — 押せる場所を必ず用意する */}
          <div className="rounded border border-dashed border-[var(--ui-border)] p-3 text-xs">
            <p className="text-[var(--ui-text-muted)]">
              GTFS ファイルが無くてもかまいません。
              <strong>取り込まずに空の Dataset のまま</strong>
              テーブル編集画面を開き、agency・stops・routes などを 1
              行ずつ作れます （取り込みはあとからいつでもできます）。
            </p>
            <button
              type="button"
              onClick={() =>
                createdDatasetId !== null &&
                void navigate(`/datasets/${createdDatasetId}`)
              }
              className="mt-2 rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
            >
              取り込まずに、この Dataset を開く
            </button>
          </div>

          <Footer
            onBack={() => setStep(2)}
            onNext={startImport}
            nextLabel="取り込む"
            disabled={!canImportHere || !isSourceReady(source, limits.data)}
          />
        </section>
      )}

      {/* --- ④ 実行と結果 -------------------------------------------------- */}
      {step === 4 && createdDatasetId !== null && (
        <section className="space-y-3">
          {sending && <p className="text-sm text-[var(--ui-text-muted)]">送信中…</p>}
          {running && job.data && <ImportProgressPanel job={job.data} />}
          {result !== null && (
            <ImportResultPanel datasetId={createdDatasetId} result={result} />
          )}
          {job.data?.status === "failed" && (
            <ImportFailurePanel job={job.data} />
          )}

          {(job.data?.status === "failed" ||
            job.data?.status === "canceled") && (
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => {
                  setJobId(null);
                  setStep(3);
                }}
                className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm"
              >
                取り込み元を選び直す
              </button>
              <Link
                to={`/datasets/${createdDatasetId}`}
                className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm"
              >
                Dataset を開く
              </Link>
            </div>
          )}

          {result === null &&
            !running &&
            job.data === undefined &&
            !sending && (
              <div className="space-y-2">
                <p className="text-sm text-[var(--ui-text-muted)]">
                  取り込みを開始できませんでした。
                </p>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setJobId(null);
                      setStep(3);
                    }}
                    className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm"
                  >
                    取り込み元を選び直す
                  </button>
                  <Link
                    to={`/datasets/${createdDatasetId}`}
                    className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm"
                  >
                    Dataset を開く
                  </Link>
                </div>
              </div>
            )}
        </section>
      )}
    </div>
  );
}

/** 各ステップ共通の操作行。**戻る先を必ず用意する**（行き止まりを作らない）。 */
function Footer({
  onBack,
  backLabel = "戻る",
  onNext,
  nextLabel,
  busy = false,
  disabled = false,
}: {
  onBack: () => void;
  backLabel?: string;
  onNext: () => void;
  nextLabel: string;
  busy?: boolean;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-center gap-2 border-t border-[var(--ui-border)] pt-3">
      <button
        type="button"
        onClick={onBack}
        disabled={busy}
        className="rounded border border-[var(--ui-border)] px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)] disabled:opacity-50"
      >
        {backLabel}
      </button>
      <button
        type="button"
        onClick={onNext}
        disabled={busy || disabled}
        className="ml-auto rounded bg-[var(--ui-accent)] px-4 py-1.5 text-sm font-medium text-white hover:bg-[var(--ui-accent)] disabled:opacity-50"
      >
        {busy ? "処理中…" : nextLabel}
      </button>
    </div>
  );
}
