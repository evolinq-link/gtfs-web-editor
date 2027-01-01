import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";

import { api } from "../../api/client";
import type { Page, Role, User } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { TableSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/toastContext";
import { describeError, fieldErrorMap } from "../../lib/errors";
import { useCurrentUser } from "../auth/useAuth";
import {
  validateEmail,
  validateNewPassword,
  validateUsername,
} from "../auth/authValidation";

/**
 * ユーザー管理（S-18）。admin のみ到達する。
 *
 * ルート自体は AppShell 配下に置いてあり、権限が無い利用者にはナビ項目が
 * 出ない（UI 設計 1-5）。URL 直打ちで来た場合はサーバが 403 を返し、
 * この画面はエラー状態を表示する。**フロントの分岐だけに依存しない。**
 */

const USERS_KEY = ["users"] as const;

const ROLE_LABELS: Record<Role, string> = {
  admin: "管理者",
  editor: "編集者",
  viewer: "閲覧者",
};

/**
 * **ユーザーごとの権限は、システム管理者フラグと組み合わせたときだけ効く。**
 * 一般の利用者が何をできるかは、所属する Project の役割（オーナー / 編集者 /
 * 閲覧者）で決まる（`project_scope.has_project_permission`）。「編集者: GTFS の
 * 編集ができます」とだけ書くと、ここで編集者にすれば編集できると誤解させる。
 */
const ROLE_DESCRIPTIONS: Record<Role, string> = {
  admin:
    "ユーザー管理・Project の作成と削除・プランの変更・メンバー管理ができます。システム管理者フラグが必ず付きます。Project のデータ本体は、メンバーになっている Project のみ操作できます。",
  editor:
    "システム管理者フラグと組み合わせたとき、メンバーになっている Project で GTFS の編集・取り込み・出力ができます。フラグが無ければ、できることは各 Project の役割で決まります。",
  viewer:
    "システム管理者フラグと組み合わせたとき、メンバーになっている Project を閲覧できます。フラグが無ければ、できることは各 Project の役割で決まります。",
};

const SELF_REASON = "自分自身は変更できません。他の管理者に依頼してください";

function useUsers(params: { page: number; q?: string | undefined }) {
  return useQuery({
    queryKey: [...USERS_KEY, "list", params],
    queryFn: () =>
      api.get<Page<User>>("/api/users", {
        query: { page: params.page, page_size: 50, q: params.q },
      }),
  });
}

function useCreateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: { username: string; email: string; password: string; role: Role }) =>
      api.post<User>("/api/users", payload),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: USERS_KEY }),
  });
}

function useUpdateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: {
      id: number;
      version: number;
      role?: Role;
      is_system_admin?: boolean;
    }) => {
      const { id, ...body } = payload;
      return api.patch<User>(`/api/users/${id}`, body);
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: USERS_KEY }),
  });
}

function useReactivateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (user: User) =>
      api.patch<User>(`/api/users/${user.id}`, { version: user.version, is_active: true }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: USERS_KEY }),
  });
}

function useResetPassword() {
  return useMutation({
    mutationFn: (payload: { id: number; newPassword: string }) =>
      api.post<{ revoked: number }>(`/api/users/${payload.id}/password`, {
        new_password: payload.newPassword,
      }),
  });
}

function useRevokeSessions() {
  return useMutation({
    mutationFn: (id: number) => api.delete<{ revoked: number }>(`/api/users/${id}/sessions`),
  });
}

function useDeactivateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.delete<void>(`/api/users/${id}`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: USERS_KEY }),
  });
}

export function UsersPage() {
  // **確定した検索を履歴へ残す。** 入力中は下書きに持ち、Enter / 検索で
  // 確定する。戻る・進むで URL と入力欄が一致する。
  const [searchParams, setSearchParams] = useSearchParams();
  const page = Number(searchParams.get("page") ?? "1");
  const keyword = searchParams.get("q") ?? "";
  const [searchDraft, setSearchDraft] = useState(keyword);
  useEffect(() => {
    setSearchDraft(keyword);
  }, [keyword]);
  const commitKeyword = (next: string = searchDraft) => {
    const params = new URLSearchParams(searchParams);
    const trimmed = next.trim();
    if (trimmed) params.set("q", trimmed);
    else params.delete("q");
    params.set("page", "1");
    setSearchDraft(trimmed);
    if (params.toString() === searchParams.toString()) return;
    setSearchParams(params);
  };
  const [creating, setCreating] = useState(false);
  const [deactivateTarget, setDeactivateTarget] = useState<User | null>(null);
  const [passwordTarget, setPasswordTarget] = useState<User | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<User | null>(null);
  const [systemAdminTarget, setSystemAdminTarget] = useState<{
    user: User;
    next: boolean;
  } | null>(null);

  const users = useUsers({ page, q: keyword || undefined });
  const updateUser = useUpdateUser();
  const deactivate = useDeactivateUser();
  const reactivate = useReactivateUser();
  const revokeSessions = useRevokeSessions();
  const toast = useToast();
  const currentUser = useCurrentUser();

  return (
    <div>
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-base font-semibold">ユーザー管理</h1>
          <p className="mt-0.5 text-sm text-slate-600 dark:text-slate-400">
            一般の利用者ができることは、所属する Project
            の役割で決まります。ここでの権限は、システム管理者フラグと組み合わせて Project の役割を超えて操作するための設定です。Project のデータ本体を見るには、その Project のメンバーである必要があります。無効化してもユーザーの行は残ります（操作履歴を保つため）。
          </p>
        </div>
        <button
          type="button"
          onClick={() => setCreating(true)}
          className="rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700"
        >
          + ユーザーを追加
        </button>
      </div>

      <form
        className="mt-4 flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          commitKeyword();
        }}
      >
        <label htmlFor="user-search" className="sr-only">
          ユーザーを検索
        </label>
        <input
          id="user-search"
          type="search"
          placeholder="ユーザー名・メールで検索"
          value={searchDraft}
          onChange={(event) => setSearchDraft(event.target.value)}
          className="w-full max-w-xs rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
        />
        <button
          type="submit"
          className="rounded border border-slate-300 px-2.5 py-1.5 text-sm hover:bg-slate-50 dark:border-slate-600 dark:hover:bg-slate-800"
        >
          検索
        </button>
        {(keyword !== "" || searchDraft !== "") && (
          <button
            type="button"
            onClick={() => {
              setSearchDraft("");
              commitKeyword("");
            }}
            className="rounded border border-slate-300 px-2.5 py-1.5 text-xs hover:bg-slate-50 dark:border-slate-600 dark:hover:bg-slate-800"
          >
            検索を解除
          </button>
        )}
      </form>

      <div className="mt-3 overflow-hidden rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        {users.isPending ? (
          <TableSkeleton rows={6} columns={6} label="ユーザー一覧を読み込み中…" />
        ) : users.isError ? (
          <UsersError error={users.error} />
        ) : (
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 text-left text-xs text-slate-500 dark:border-slate-800">
              <tr>
                <th className="px-3 py-2 font-medium">ユーザー名</th>
                <th className="px-3 py-2 font-medium">メール</th>
                <th className="px-3 py-2 font-medium">権限</th>
                <th className="px-3 py-2 font-medium">
                  システム管理者
                  <span className="ml-1 font-normal text-slate-400" title="Project の所属に関わらず、全ての事業者を横断して見られるようになります。所属していない Project でできることは「権限」で決まり、所属している Project ではその役割でできることも引き続き使えます。">
                    ⓘ
                  </span>
                </th>
                <th className="px-3 py-2 font-medium">状態</th>
                <th className="px-3 py-2 font-medium">最終ログイン</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {users.data.items.map((user) => {
                const isSelf = currentUser?.id === user.id;
                return (
                <tr
                  key={user.id}
                  className="border-b border-slate-100 last:border-0 dark:border-slate-800"
                >
                  <td className="px-3 py-2 font-medium">{user.username}</td>
                  <td className="px-3 py-2 text-slate-600 dark:text-slate-400">{user.email}</td>
                  <td className="px-3 py-2">
                    <select
                      value={user.role}
                      aria-label={`${user.username} の権限`}
                      // **自分の権限は変えられない**（サーバが 403 を返す。押せるのに
                      // 失敗する操作を出さない）
                      disabled={updateUser.isPending || !user.is_active || isSelf}
                      title={isSelf ? SELF_REASON : undefined}
                      onChange={(event) =>
                        updateUser.mutate(
                          {
                            id: user.id,
                            version: user.version,
                            role: event.target.value as Role,
                          },
                          {
                            onSuccess: () => toast.showSuccess("権限を変更しました"),
                            onError: (error) => toast.showError(error),
                          },
                        )
                      }
                      className="rounded border border-slate-300 px-1.5 py-0.5 text-xs disabled:opacity-50 dark:border-slate-600 dark:bg-slate-950"
                    >
                      {(Object.keys(ROLE_LABELS) as Role[]).map((role) => (
                        <option key={role} value={role}>
                          {ROLE_LABELS[role]}
                        </option>
                      ))}
                    </select>
                    {/* **表示専用。** role はグローバルな値のままで変えない
                        （オンラインサインアップは常に role="viewer" だが、
                        自分の Project では owner ＝ 実質すべて操作できる）。
                        管理者がここだけ見て「閲覧専用」と誤解しないように添える */}
                    {user.is_project_owner && (
                      <span
                        className="ml-1.5 rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                        title="自分の Project ではオーナー（作成・編集・取り込み・出力など、ほぼ全ての操作が可能）です。"
                      >
                        オーナー
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {(() => {
                      const lockedByRole = user.role === "admin";
                      const disabledReason = !user.is_active
                        ? "無効化されているユーザーは変更できません"
                        : isSelf
                          ? SELF_REASON
                          : lockedByRole
                            ? "権限が管理者の間は必須です（先に権限を変更してください）"
                            : null;
                      return (
                        <label
                          className="inline-flex items-center gap-1.5"
                          title={disabledReason ?? undefined}
                        >
                          <input
                            type="checkbox"
                            checked={user.is_system_admin}
                            aria-label={`${user.username} をシステム管理者にする`}
                            disabled={updateUser.isPending || disabledReason !== null}
                            onChange={(event) =>
                              setSystemAdminTarget({ user, next: event.target.checked })
                            }
                          />
                        </label>
                      );
                    })()}
                  </td>
                  <td className="px-3 py-2">
                    {user.is_active ? (
                      <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-xs text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
                        有効
                      </span>
                    ) : (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                        無効
                      </span>
                    )}
                  </td>
                  <td className="tabular px-3 py-2 text-xs text-slate-500">
                    {user.last_login_at
                      ? new Date(user.last_login_at).toLocaleString("ja-JP")
                      : "—"}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-right">
                    {user.is_active ? (
                      <>
                        <button
                          type="button"
                          onClick={() => setPasswordTarget(user)}
                          className="rounded px-2 py-1 text-xs text-sky-700 hover:bg-sky-50 dark:text-sky-400 dark:hover:bg-sky-950"
                        >
                          パスワード再設定
                        </button>
                        <button
                          type="button"
                          onClick={() => setRevokeTarget(user)}
                          disabled={isSelf}
                          title={
                            isSelf
                              ? "自分のログインは、右上のメニューの「ログアウト」で終えてください"
                              : "このユーザーが開いている全てのセッションを終了させます"
                          }
                          className="rounded px-2 py-1 text-xs text-sky-700 hover:bg-sky-50 disabled:opacity-40 dark:text-sky-400 dark:hover:bg-sky-950"
                        >
                          ログアウトさせる
                        </button>
                        <button
                          type="button"
                          onClick={() => setDeactivateTarget(user)}
                          disabled={isSelf}
                          title={isSelf ? SELF_REASON : undefined}
                          className="rounded px-2 py-1 text-xs text-red-700 hover:bg-red-50 disabled:opacity-40 dark:text-red-400 dark:hover:bg-red-950"
                        >
                          無効化
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        disabled={reactivate.isPending}
                        onClick={() =>
                          reactivate.mutate(user, {
                            onSuccess: () =>
                              toast.showSuccess("ユーザーを有効に戻しました", user.username),
                            onError: (error) => toast.showError(error),
                          })
                        }
                        className="rounded px-2 py-1 text-xs text-emerald-700 hover:bg-emerald-50 disabled:opacity-40 dark:text-emerald-400 dark:hover:bg-emerald-950"
                      >
                        有効に戻す
                      </button>
                    )}
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      <div className="mt-4 rounded-lg border border-slate-200 bg-white p-3 text-xs dark:border-slate-800 dark:bg-slate-900">
        <p className="font-medium">権限の内容</p>
        <dl className="mt-2 grid gap-1">
          {(Object.keys(ROLE_LABELS) as Role[]).map((role) => (
            <div key={role} className="flex gap-2">
              <dt className="w-16 shrink-0 text-slate-500">{ROLE_LABELS[role]}</dt>
              <dd className="text-slate-600 dark:text-slate-400">{ROLE_DESCRIPTIONS[role]}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-3 font-medium">システム管理者</p>
        <p className="mt-1 text-slate-600 dark:text-slate-400">
          権限とは独立の設定です。Project
          への所属に関わらず全ての事業者を横断して見られるようにします。所属していない Project
          でできることは権限で決まり、所属している Project
          ではその役割でできることも引き続き使えます。通常の運用では、事業者ごとの担当者は各
          Project 内の役割（オーナー / 編集者 / 閲覧者）だけで十分です。
        </p>
      </div>

      {creating && (
        <CreateUserDialog
          onClose={() => setCreating(false)}
          onCreated={(username) => {
            setCreating(false);
            toast.showSuccess("ユーザーを作成しました", username);
          }}
        />
      )}

      {deactivateTarget && (
        <ConfirmDialog
          open
          title={`「${deactivateTarget.username}」を無効化`}
          confirmLabel="無効化"
          destructive
          busy={deactivate.isPending}
          onConfirm={() =>
            deactivate.mutate(deactivateTarget.id, {
              onSuccess: () => {
                toast.showSuccess("ユーザーを無効化しました", deactivateTarget.username);
                setDeactivateTarget(null);
              },
              onError: (error) => {
                toast.showError(error);
                setDeactivateTarget(null);
              },
            })
          }
          onCancel={() => setDeactivateTarget(null)}
        >
          <p>このユーザーはログインできなくなり、開いているセッションもすべて解除されます。</p>
          <p className="mt-2 text-xs text-slate-500">
            行そのものは削除しません。過去の操作履歴から辿れるようにするためです。
          </p>
        </ConfirmDialog>
      )}

      {passwordTarget && (
        <ResetPasswordDialog
          user={passwordTarget}
          onClose={() => setPasswordTarget(null)}
          onDone={(revoked) => {
            toast.showSuccess(
              "パスワードを再設定しました",
              `${passwordTarget.username}（セッション ${revoked} 件を終了）`,
            );
            setPasswordTarget(null);
          }}
        />
      )}

      {revokeTarget && (
        <ConfirmDialog
          open
          title={`「${revokeTarget.username}」をログアウトさせる`}
          confirmLabel="ログアウトさせる"
          destructive
          busy={revokeSessions.isPending}
          onConfirm={() =>
            revokeSessions.mutate(revokeTarget.id, {
              onSuccess: (result) => {
                toast.showSuccess(
                  "セッションを終了しました",
                  `${revokeTarget.username}（${result.revoked} 件）`,
                );
                setRevokeTarget(null);
              },
              onError: (error) => {
                toast.showError(error);
                setRevokeTarget(null);
              },
            })
          }
          onCancel={() => setRevokeTarget(null)}
        >
          <p>
            このユーザーが開いている全てのセッションを終了します。アカウントは有効なままなので、もう一度ログインすれば使えます。
          </p>
          <p className="mt-2 text-xs text-slate-500">
            端末の紛失やパスワード漏えいの疑いがあるときは、続けてパスワードも再設定してください。
          </p>
        </ConfirmDialog>
      )}

      {systemAdminTarget && (
        <ConfirmDialog
          open
          title={
            systemAdminTarget.next
              ? `「${systemAdminTarget.user.username}」にシステム管理者権限を付与`
              : `「${systemAdminTarget.user.username}」のシステム管理者権限を解除`
          }
          confirmLabel={systemAdminTarget.next ? "付与する" : "解除する"}
          destructive={systemAdminTarget.next}
          busy={updateUser.isPending}
          onConfirm={() =>
            updateUser.mutate(
              {
                id: systemAdminTarget.user.id,
                version: systemAdminTarget.user.version,
                is_system_admin: systemAdminTarget.next,
              },
              {
                onSuccess: () => {
                  toast.showSuccess(
                    systemAdminTarget.next
                      ? "システム管理者権限を付与しました"
                      : "システム管理者権限を解除しました",
                    systemAdminTarget.user.username,
                  );
                  setSystemAdminTarget(null);
                },
                onError: (error) => {
                  toast.showError(error);
                  setSystemAdminTarget(null);
                },
              },
            )
          }
          onCancel={() => setSystemAdminTarget(null)}
        >
          {systemAdminTarget.next ? (
            <p>
              以後、Project への所属に関わらず、全ての事業者のデータを見られるようになります。所属していない
              Project でできる操作は、このユーザーの権限（
              {ROLE_LABELS[systemAdminTarget.user.role]}）で決まります。
            </p>
          ) : (
            <p>
              以後、所属している Project 内でのみ操作できるようになります（その Project
              内での役割に基づく権限は維持されます）。
            </p>
          )}
        </ConfirmDialog>
      )}
    </div>
  );
}

function ResetPasswordDialog({
  user,
  onClose,
  onDone,
}: {
  user: User;
  onClose: () => void;
  onDone: (revoked: number) => void;
}) {
  const [password, setPassword] = useState("");
  const reset = useResetPassword();
  const fieldMessages = fieldErrorMap(reset.error);
  const display = reset.error ? describeError(reset.error) : null;
  const errorText =
    fieldMessages.new_password ??
    (display && display.presentation !== "toast" ? display.message : null);
  const blockedReason = validateNewPassword(password);

  return (
    <ConfirmDialog
      open
      title={`「${user.username}」のパスワードを再設定`}
      confirmLabel="再設定する"
      busy={reset.isPending}
      disabledReason={blockedReason}
      onConfirm={() =>
        reset.mutate(
          { id: user.id, newPassword: password },
          { onSuccess: (result) => onDone(result.revoked) },
        )
      }
      onCancel={onClose}
    >
      <div className="flex flex-col gap-2">
        <p>
          新しいパスワードを本人に安全な方法で伝えてください。再設定すると、このユーザーの全てのセッションが終了します。
        </p>
        <label htmlFor="reset-password" className="block text-sm font-medium">
          新しいパスワード
        </label>
        <input
          id="reset-password"
          type="password"
          autoComplete="new-password"
          autoFocus
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
        />
        <p className="text-xs text-slate-500">12 文字以上。本人に変更を促してください。</p>
        {errorText && (
          <p role="alert" className="text-xs text-red-700 dark:text-red-400">
            {errorText}
          </p>
        )}
      </div>
    </ConfirmDialog>
  );
}

function UsersError({ error }: { error: unknown }) {
  const display = describeError(error);
  return (
    <div className="px-4 py-8 text-center">
      <p className="text-sm font-medium text-red-700 dark:text-red-400">{display.title}</p>
      <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{display.message}</p>
      {display.hint && <p className="mt-1 text-xs text-slate-500">{display.hint}</p>}
    </div>
  );
}

function CreateUserDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (username: string) => void;
}) {
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [touched, setTouched] = useState({
    username: false,
    email: false,
    password: false,
  });
  const create = useCreateUser();
  const toast = useToast();

  const fieldMessages = fieldErrorMap(create.error);
  const display = create.error ? describeError(create.error) : null;
  const usernameError = validateUsername(username);
  const emailError = validateEmail(email);
  const passwordError = validateNewPassword(password);
  const blockedReason = usernameError ?? emailError ?? passwordError;

  return (
    <ConfirmDialog
      open
      title="ユーザーを追加"
      confirmLabel="作成"
      busy={create.isPending}
      disabledReason={blockedReason}
      onConfirm={() =>
        create.mutate(
          {
            username: username.trim(),
            email: email.trim(),
            password,
            role,
          },
          {
            onSuccess: () => onCreated(username.trim()),
            onError: (error) => toast.showError(error),
          },
        )
      }
      onCancel={onClose}
    >
      <div className="flex flex-col gap-3">
        <div>
          <label htmlFor="new-username" className="block text-sm font-medium">
            ユーザー名 <span className="text-red-600">*</span>
          </label>
          <input
            id="new-username"
            type="text"
            required
            autoFocus
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, username: true }))}
            aria-invalid={
              (touched.username && usernameError !== null) ||
              fieldMessages.username !== undefined
            }
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
          />
          <p className="mt-1 text-xs text-slate-500">英数字と . _ @ - が使えます。</p>
          {touched.username && usernameError && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{usernameError}</p>
          )}
          {fieldMessages.username && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{fieldMessages.username}</p>
          )}
        </div>

        <div>
          <label htmlFor="new-email" className="block text-sm font-medium">
            メールアドレス <span className="text-red-600">*</span>
          </label>
          <input
            id="new-email"
            type="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, email: true }))}
            aria-invalid={
              (touched.email && emailError !== null) || fieldMessages.email !== undefined
            }
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
          />
          {touched.email && emailError && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{emailError}</p>
          )}
          {fieldMessages.email && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{fieldMessages.email}</p>
          )}
        </div>

        <div>
          <label htmlFor="new-password" className="block text-sm font-medium">
            初期パスワード <span className="text-red-600">*</span>
          </label>
          <input
            id="new-password"
            type="password"
            required
            autoComplete="new-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, password: true }))}
            aria-invalid={
              (touched.password && passwordError !== null) ||
              fieldMessages.password !== undefined
            }
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
          />
          <p className="mt-1 text-xs text-slate-500">12 文字以上。本人に変更を促してください。</p>
          {touched.password && passwordError && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{passwordError}</p>
          )}
          {fieldMessages.password && (
            <p className="mt-1 text-xs text-red-700 dark:text-red-400">{fieldMessages.password}</p>
          )}
        </div>

        <div>
          <label htmlFor="new-role" className="block text-sm font-medium">
            権限
          </label>
          <select
            id="new-role"
            value={role}
            onChange={(event) => setRole(event.target.value as Role)}
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-950"
          >
            {(Object.keys(ROLE_LABELS) as Role[]).map((value) => (
              <option key={value} value={value}>
                {ROLE_LABELS[value]}
              </option>
            ))}
          </select>
          <p className="mt-1 text-xs text-slate-500">{ROLE_DESCRIPTIONS[role]}</p>
        </div>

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
