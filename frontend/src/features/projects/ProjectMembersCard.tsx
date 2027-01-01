import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../../api/client";
import type { Page, User } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { ListSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError } from "../../lib/errors";
import type { ProjectMember, ProjectMemberRole } from "./useProjectMembers";
import {
  useAddProjectMember,
  useProjectMembers,
  useRemoveProjectMember,
  useUpdateProjectMemberRole,
} from "./useProjectMembers";

/**
 * Project メンバー管理（複数事業者対応 / 設計書 E-11）。
 *
 * **新しいユーザーはここでは作らない。** ユーザー作成は「ユーザー管理」画面の
 * 役割であり、この画面は「既にいるユーザーを、この Project に owner /
 * editor / viewer として紐づける」ことだけを行う（Project が既に選ばれている
 * 文脈で、あとはユーザーを選ぶだけでよい、という判断による）。
 *
 * v1 ではメンバーの追加・変更・削除は `manage_projects`（システム管理者）限定。
 * 呼び出し元の `ProjectDetailPage` がこのカードごと非表示にする。
 */

const ROLE_LABELS: Record<ProjectMemberRole, string> = {
  owner: "オーナー",
  editor: "編集者",
  viewer: "閲覧者",
};

const ROLE_DESCRIPTIONS: Record<ProjectMemberRole, string> = {
  owner: "この Project 内の GTFS 編集・取り込み・出力・監査ログ閲覧などが全てできます。",
  editor: "GTFS の編集・取り込み・出力ができます。Dataset の作成削除はできません。",
  viewer: "この Project の閲覧のみです。",
};

const SEARCH_DEBOUNCE_MS = 250;
const SEARCH_LIMIT = 10;

export function ProjectMembersCard({ projectId }: { projectId: number }) {
  const [open, setOpen] = useState(false);
  const [removeTarget, setRemoveTarget] = useState<ProjectMember | null>(null);

  const members = useProjectMembers(projectId);
  const addMember = useAddProjectMember(projectId);
  const updateRole = useUpdateProjectMemberRole(projectId);
  const removeMember = useRemoveProjectMember(projectId);
  const toast = useToast();

  return (
    <section className="rounded border border-slate-200 dark:border-slate-800">
      <div className="flex flex-wrap items-center gap-2 px-4 py-2">
        <h2 className="text-sm font-semibold">メンバー</h2>
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {members.data
            ? `${members.data.length} 人がこの Project に所属`
            : "この Project にアクセスできるユーザー"}
        </span>
        <button
          type="button"
          onClick={() => setOpen((previous) => !previous)}
          className="ml-auto rounded border border-slate-300 px-2 py-1 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          {open ? "閉じる" : "管理する"}
        </button>
      </div>

      {open && (
        <div className="space-y-3 border-t border-slate-200 px-4 py-3 dark:border-slate-800">
          {members.isPending && (
            <ListSkeleton rows={3} label="メンバーを読み込み中…" />
          )}

          {members.isError && (
            <p className="text-sm text-rose-700 dark:text-rose-400">
              {ApiError.is(members.error)
                ? describeError(members.error).message
                : "メンバーを取得できませんでした。"}
            </p>
          )}

          {members.data && members.data.length > 0 && (
            <ul className="divide-y divide-slate-200 rounded border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
              {members.data.map((member) => (
                <li
                  key={member.id}
                  className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm"
                >
                  <span className="font-medium">{member.user.username}</span>
                  <select
                    value={member.role}
                    aria-label={`${member.user.username} の役割`}
                    disabled={updateRole.isPending}
                    onChange={(event) =>
                      updateRole.mutate(
                        {
                          memberId: member.id,
                          version: member.version,
                          role: event.target.value as ProjectMemberRole,
                        },
                        {
                          onSuccess: () => toast.showSuccess("役割を変更しました"),
                          onError: (error) => toast.showError(error),
                        },
                      )
                    }
                    className="rounded border border-slate-300 px-1.5 py-0.5 text-xs disabled:opacity-50 dark:border-slate-600 dark:bg-slate-950"
                  >
                    {(Object.keys(ROLE_LABELS) as ProjectMemberRole[]).map((role) => (
                      <option key={role} value={role}>
                        {ROLE_LABELS[role]}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => setRemoveTarget(member)}
                    className="ml-auto rounded px-2 py-1 text-xs text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950"
                  >
                    解除
                  </button>
                </li>
              ))}
            </ul>
          )}

          <AddMemberForm
            existingUserIds={new Set((members.data ?? []).map((member) => member.user.id))}
            busy={addMember.isPending}
            onAdd={(userId, role) =>
              addMember.mutate(
                { user_id: userId, role },
                {
                  onSuccess: () => toast.showSuccess("メンバーを追加しました"),
                  onError: (error) => toast.showError(error),
                },
              )
            }
          />

          <div className="rounded border border-slate-200 px-3 py-2 text-xs dark:border-slate-800">
            <p className="font-medium">役割の内容</p>
            <dl className="mt-1 grid gap-1">
              {(Object.keys(ROLE_LABELS) as ProjectMemberRole[]).map((role) => (
                <div key={role} className="flex gap-2">
                  <dt className="w-16 shrink-0 text-slate-500">{ROLE_LABELS[role]}</dt>
                  <dd className="text-slate-600 dark:text-slate-400">
                    {ROLE_DESCRIPTIONS[role]}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        </div>
      )}

      {removeTarget && (
        <ConfirmDialog
          open
          title={`「${removeTarget.user.username}」をこの Project から外す`}
          confirmLabel="解除"
          destructive
          busy={removeMember.isPending}
          onConfirm={() =>
            removeMember.mutate(removeTarget.id, {
              onSuccess: () => {
                toast.showSuccess("メンバーを解除しました", removeTarget.user.username);
                setRemoveTarget(null);
              },
              onError: (error) => {
                toast.showError(error);
                setRemoveTarget(null);
              },
            })
          }
          onCancel={() => setRemoveTarget(null)}
        >
          <p>このユーザーはこの Project にアクセスできなくなります。ユーザー自体は消えません。</p>
        </ConfirmDialog>
      )}
    </section>
  );
}

function AddMemberForm({
  existingUserIds,
  busy,
  onAdd,
}: {
  existingUserIds: Set<number>;
  busy: boolean;
  onAdd: (userId: number, role: ProjectMemberRole) => void;
}) {
  const [keyword, setKeyword] = useState("");
  const [debounced, setDebounced] = useState("");
  const [open, setOpen] = useState(false);
  const [candidates, setCandidates] = useState<User[]>([]);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<User | null>(null);
  const [role, setRole] = useState<ProjectMemberRole>("editor");
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(keyword), SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [keyword]);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setLoading(true);
    api
      .get<Page<User>>("/api/users", {
        query: { q: debounced || undefined, page_size: SEARCH_LIMIT },
        signal: controller.signal,
      })
      .then((response) => setCandidates(response.items))
      .catch((cause: unknown) => {
        if (cause instanceof DOMException && cause.name === "AbortError") return;
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, [open, debounced]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  return (
    <div className="flex flex-wrap items-end gap-2 border-t border-slate-200 pt-3 dark:border-slate-800">
      <div ref={boxRef} className="relative">
        <label className="block text-xs text-slate-600 dark:text-slate-300">
          ユーザーを選ぶ
        </label>
        <input
          value={open ? keyword : (selected?.username ?? "")}
          onChange={(event) => {
            setKeyword(event.target.value);
            setSelected(null);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          placeholder="ユーザー名・メールで検索"
          className="mt-0.5 w-56 rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
        />
        {open && (
          <ul
            role="listbox"
            className="absolute left-0 top-full z-20 mt-1 max-h-56 w-72 overflow-y-auto rounded border border-slate-300 bg-white py-1 text-xs shadow-lg dark:border-slate-700 dark:bg-slate-900"
          >
            {loading && <li className="px-2 py-1 text-slate-500">検索中…</li>}
            {!loading && candidates.length === 0 && (
              <li className="px-2 py-1 text-slate-500">該当なし</li>
            )}
            {candidates.map((user) => {
              const already = existingUserIds.has(user.id);
              return (
                <li key={user.id}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={selected?.id === user.id}
                    disabled={already}
                    onClick={() => {
                      setSelected(user);
                      setKeyword("");
                      setOpen(false);
                    }}
                    className="flex w-full items-baseline justify-between gap-2 px-2 py-1 text-left hover:bg-slate-100 disabled:opacity-40 dark:hover:bg-slate-800"
                  >
                    <span>
                      <span className="font-medium">{user.username}</span>
                      <span className="ml-1 text-slate-500">{user.email}</span>
                    </span>
                    {already && <span className="text-slate-400">追加済み</span>}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div>
        <label htmlFor="new-member-role" className="block text-xs text-slate-600 dark:text-slate-300">
          役割
        </label>
        <select
          id="new-member-role"
          value={role}
          onChange={(event) => setRole(event.target.value as ProjectMemberRole)}
          className="mt-0.5 rounded border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
        >
          {(Object.keys(ROLE_LABELS) as ProjectMemberRole[]).map((value) => (
            <option key={value} value={value}>
              {ROLE_LABELS[value]}
            </option>
          ))}
        </select>
      </div>

      <button
        type="button"
        disabled={!selected || busy}
        onClick={() => {
          if (!selected) return;
          onAdd(selected.id, role);
          setSelected(null);
        }}
        className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
      >
        {busy ? "追加中…" : "+ 追加"}
      </button>
    </div>
  );
}
