import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, ApiError } from "../../api/client";
import type { LoginResponse, LoginSuccess, MeResponse, Permission } from "../../api/types";

/**
 * 認証状態。サーバ状態として TanStack Query で扱う（UI 設計 17-1）。
 *
 * ログイン情報をローカルの state や localStorage に持たない。セッションの
 * 実体は HttpOnly Cookie とサーバ側の `user_sessions` にあり、フロントが
 * 持つコピーは常に「サーバに確認した結果のキャッシュ」でしかない。
 */

export const AUTH_QUERY_KEY = ["auth", "me"] as const;

export function useMe() {
  return useQuery<MeResponse | null>({
    queryKey: AUTH_QUERY_KEY,
    queryFn: async () => {
      try {
        // 未ログインは「エラー」ではなく「まだログインしていない状態」として
        // 扱いたいので、401 を null に変換する。silentUnauthorized で
        // ログイン画面への自動遷移も抑止する（すでにログイン画面かもしれない）。
        return await api.get<MeResponse>("/api/auth/me", { silentUnauthorized: true });
      } catch (error) {
        if (ApiError.is(error) && error.status === 401) return null;
        throw error;
      }
    },
    // 認証状態は頻繁に変わらないが、他端末での無効化を拾えるよう
    // ウィンドウ復帰時には再確認する。
    staleTime: 60_000,
    refetchOnWindowFocus: true,
    retry: false,
  });
}

export function useLogin() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (credentials: { username: string; password: string; recaptcha_token: string }) =>
      api.post<LoginResponse>("/api/auth/login", credentials),
    onSuccess: (result) => {
      // `mfa_required: true` はまだセッションが無い（コード入力待ち）ので、
      // ここではキャッシュを触らない。実際にログインが完了するのは
      // `useLoginMfa` の成功時か、MFA無しならこの時点。
      if (result.mfa_required) return;
      // 権限が変わるため、キャッシュ全体を破棄する。
      // 前の利用者の Dataset やテーブルが再取得まで見えないようにする。
      queryClient.clear();
    },
  });
}

/**
 * ログインの2段目(MFAコード)。`useLogin` が返した `challenge_token` を使う。
 *
 * `remember_device: true` を送ると、以後 `MFA_TRUST_DEVICE_DAYS` 日（既定 30）はこの端末でのMFA
 * コード入力を省略する（サーバが専用のHttpOnly Cookieを発行する）。
 */
export function useLoginMfa() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { challenge_token: string; code: string; remember_device?: boolean }) =>
      api.post<LoginSuccess>("/api/auth/login/mfa", payload),
    onSuccess: () => {
      queryClient.clear();
    },
  });
}

export function useLogout() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: () => api.post<void>("/api/auth/logout"),
    onSettled: () => {
      // 失敗しても（すでにセッションが切れている等）ローカルは捨てる。
      queryClient.clear();
    },
  });
}

export function useChangePassword() {
  return useMutation({
    mutationFn: (payload: { current_password: string; new_password: string }) =>
      api.post<{ revoked_sessions: number }>("/api/auth/password", payload),
  });
}

/**
 * 経路探索エンジン(GraphHopper)の API キー — 利用者ごとの設定。
 *
 * 応答は最新の `MeResponse` なので、そのままキャッシュへ入れる
 * （`routing_api_key_configured` が画面にすぐ反映される）。
 */
export function useSetRoutingApiKey() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { api_key: string }) =>
      api.put<MeResponse>("/api/auth/routing-key", payload),
    onSuccess: (result) => {
      queryClient.setQueryData(AUTH_QUERY_KEY, result);
    },
  });
}

export function useClearRoutingApiKey() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: () => api.delete<MeResponse>("/api/auth/routing-key"),
    onSuccess: (result) => {
      queryClient.setQueryData(AUTH_QUERY_KEY, result);
    },
  });
}

/** セルフサービスのパスワードリセット(要求段階)。応答は常に同一の文言。 */
export function useRequestPasswordReset() {
  return useMutation({
    mutationFn: (payload: { email: string; recaptcha_token: string }) =>
      api.post<{ message: string }>("/api/auth/password-reset/request", payload),
  });
}

/** セルフサービスのパスワードリセット(完了段階)。メール内のリンクの token を使う。 */
export function useConfirmPasswordReset() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { token: string; new_password: string }) =>
      api.post<{ revoked_sessions: number }>("/api/auth/password-reset/confirm", payload),
    onSuccess: () => {
      // リセット後は旧セッションが失効している。ログイン済みキャッシュを残すと
      // ログイン画面へ戻っても RedirectIfAuthenticated が古い利用者を表示する。
      queryClient.clear();
    },
  });
}

/** オンラインサインアップ(要求段階)。応答は常に同一の文言。 */
export function useRequestSignup() {
  return useMutation({
    mutationFn: (payload: { email: string; recaptcha_token: string }) =>
      api.post<{ message: string }>("/api/auth/signup/request", payload),
  });
}

/**
 * オンラインサインアップ(完了段階)。メール内のリンクの token に加えて
 * ユーザー名・パスワードを送る。成功するとアカウント作成 + 自動ログインまで
 * 完了する(`useLogin` の非MFA成功時と同じ応答形)。
 */
export function useConfirmSignup() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      token: string;
      username: string;
      password: string;
      organization_name: string;
    }) => api.post<LoginResponse>("/api/auth/signup/confirm", payload),
    onSuccess: () => {
      queryClient.clear();
    },
  });
}

/** MFA設定を開始する。まだ有効化はしない(`useConfirmMfaSetup` で確認するまで)。 */
export function useSetupMfa() {
  return useMutation({
    mutationFn: () => api.post<{ provisioning_uri: string }>("/api/auth/mfa/setup"),
  });
}

/** MFAを有効化する。復旧コードはこの応答でしか平文が見えない。 */
export function useConfirmMfaSetup() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: { code: string }) =>
      api.post<{ recovery_codes: string[] }>("/api/auth/mfa/confirm", payload),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY }),
  });
}

/** MFAを無効化する。現在のパスワードでの再確認を要求する。 */
export function useDisableMfa() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: { current_password: string }) =>
      api.post<void>("/api/auth/mfa/disable", payload),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY }),
  });
}

/** 「この端末を記憶する」をすべて解除する（今使っている端末も含む）。 */
export function useRevokeAllTrustedDevices() {
  return useMutation({
    mutationFn: () => api.post<{ revoked: number }>("/api/auth/mfa/trust/revoke-all"),
  });
}

/**
 * 権限の判定（UI 設計 1-5）。
 *
 * **Role 文字列で分岐しない。** サーバが返す権限フラグだけを見る。
 * Role が増えたときにフロント側を探し回らずに済む。
 */
export function usePermission(permission: Permission): boolean {
  const { data } = useMe();
  return data?.permissions[permission] ?? false;
}

export function useCurrentUser() {
  const { data } = useMe();
  return data?.user ?? null;
}
