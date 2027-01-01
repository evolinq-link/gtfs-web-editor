import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { Page, Project, ProjectPlan } from "../../api/types";
import { NEW_ROW_DEFAULTS } from "../../lib/queryKeys";
import { usePermission } from "../auth/useAuth";
import { soloFreeProject } from "./soloFree";

/**
 * Project のサーバ状態。
 *
 * クエリキーの設計と無効化ルールは UI 設計 17-2 / 17-3 に従う。
 * 無効化の対応を各コンポーネントに散らさない（散らすと「編集したのに
 * 一覧が古いまま」が必ず起きる）。
 */

export const PROJECTS_KEY = ["projects"] as const;

// `exactOptionalPropertyTypes` を有効にしているため、省略可能な項目には
// 明示的に undefined を許す。呼び出し側で `q: keyword || undefined` と
// 書けるようにするため。
interface ProjectListParams {
  page?: number | undefined;
  pageSize?: number | undefined;
  q?: string | undefined;
  sort?: string | undefined;
}

export function projectsQueryKey(params: ProjectListParams) {
  return [...PROJECTS_KEY, "list", params] as const;
}

export function useProjects(params: ProjectListParams = {}) {
  return useQuery({
    queryKey: projectsQueryKey(params),
    queryFn: () =>
      api.get<Page<Project>>("/api/projects", {
        query: {
          page: params.page,
          page_size: params.pageSize,
          q: params.q,
          sort: params.sort,
        },
      }),
    // 一覧はページングとフィルタの組み合わせごとにキャッシュされる。
    // 直前のページへ戻る操作を速くするため、少しの間は再取得しない。
    staleTime: 10_000,
  });
}

export function useProject(projectId: number) {
  return useQuery({
    queryKey: [...PROJECTS_KEY, projectId] as const,
    queryFn: () => api.get<Project>(`/api/projects/${projectId}`),
  });
}

/**
 * 所属 Project がちょうど 1 件、かつ Free プランなら、その Project を返す。
 *
 * **Free プランの 1 人利用者に「プロジェクト」を意識させないための判定。**
 * 自己サインアップは常にこの形（Project 1 件・Free）になる。Project が
 * 複数ある、または Basic プランの場合は通常どおり Project の概念を見せる
 * （Basic は複数事業者運用や共同編集を想定しており、切り替え自体に意味がある）。
 */
export function useSoloFreeProject() {
  const query = useProjects({ pageSize: 5 });
  const canManageProjects = usePermission("manage_projects");
  return { project: soloFreeProject(query.data, canManageProjects), isPending: query.isPending };
}

export function useCreateProject() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: { name: string; description: string | null }) =>
      api.post<Project>("/api/projects", payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PROJECTS_KEY });
    },
  });
}

export function useUpdateProject() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: {
      id: number;
      version: number;
      name?: string;
      description?: string | null;
      plan?: ProjectPlan;
    }) => {
      const { id, ...body } = payload;
      return api.patch<Project>(`/api/projects/${id}`, body);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PROJECTS_KEY });
    },
  });
}

export function useDeleteProject() {
  const queryClient = useQueryClient();

  return useMutation({
    // 削除も version を要求する（API 設計 1-8）。
    // 表示後に他者が変更した行を消す事故を防ぐ。
    mutationFn: (payload: { id: number; version: number }) =>
      api.delete<void>(`/api/projects/${payload.id}`, {
        query: { version: payload.version },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: PROJECTS_KEY });
    },
  });
}

// -----------------------------------------------------------------------------
// 事業者情報（設計書 E-10 / API 設計 4-5）
// -----------------------------------------------------------------------------
export interface AgencyProfile {
  project_id: number;
  /** 1 度でも保存したか。全項目が空の状態と未設定を区別する。 */
  configured: boolean;

  agency_id: string | null;
  agency_name: string | null;
  agency_url: string | null;
  agency_phone: string | null;
  agency_email: string | null;
  agency_fare_url: string | null;

  publisher_name: string | null;
  publisher_url: string | null;

  official_name: string | null;
  zip_number: string | null;
  address: string | null;
  president_pos: string | null;
  president_name: string | null;

  version: number;
  updated_at: string | null;
}

export type AgencyProfileFields = Omit<
  AgencyProfile,
  "project_id" | "configured" | "version" | "updated_at"
>;

export function agencyProfileKey(projectId: number) {
  return [...PROJECTS_KEY, projectId, "agency-profile"] as const;
}

export function useAgencyProfile(projectId: number) {
  return useQuery({
    queryKey: agencyProfileKey(projectId),
    queryFn: () => api.get<AgencyProfile>(`/api/projects/${projectId}/agency-profile`),
    enabled: Number.isFinite(projectId),
  });
}

/**
 * 事業者情報の保存。
 *
 * **Dataset のキャッシュは捨てない。** 保存しても既存の行は変わらないためで、
 * 影響するのは以後の「+ 新規」の初期値だけである。捨てると「会社概要を直したら
 * 表が変わるのか」と誤解させる（設計書 E-10）。ただし初期値のクエリは
 * `new-row-defaults` としてテーブル配下にあるので、そこだけは捨てる。
 */
export function useSaveAgencyProfile(projectId: number) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: AgencyProfileFields & { version: number | null }) =>
      api.put<AgencyProfile>(`/api/projects/${projectId}/agency-profile`, payload),
    onSuccess: (saved) => {
      queryClient.setQueryData(agencyProfileKey(projectId), saved);
      // **初期値のクエリだけを捨てる。** Dataset を横断するので前方一致では
      // 届かず、目印（NEW_ROW_DEFAULTS）で拾う
      void queryClient.invalidateQueries({
        predicate: (query) => query.queryKey.includes(NEW_ROW_DEFAULTS),
      });
    },
  });
}
