import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { ActorRef } from "../../api/types";
import { PROJECTS_KEY } from "./useProjects";

/**
 * Project メンバーのサーバ状態（複数事業者対応 / 設計書 E-11）。
 *
 * `owner` は `project_members.role` だけの語彙で、グローバルな `Role`
 * （admin/editor/viewer）とは別物（`app/models/project_member.py` 参照）。
 * 混同を避けるため、この画面専用の型として分けている。
 */

export type ProjectMemberRole = "owner" | "editor" | "viewer";

export interface ProjectMember {
  id: number;
  project_id: number;
  user: ActorRef;
  role: ProjectMemberRole;
  created_at: string;
  updated_at: string;
  version: number;
}

export function projectMembersKey(projectId: number) {
  return [...PROJECTS_KEY, projectId, "members"] as const;
}

export function useProjectMembers(projectId: number) {
  return useQuery({
    queryKey: projectMembersKey(projectId),
    queryFn: () => api.get<ProjectMember[]>(`/api/projects/${projectId}/members`),
    enabled: Number.isFinite(projectId),
  });
}

export function useAddProjectMember(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: { user_id: number; role: ProjectMemberRole }) =>
      api.post<ProjectMember>(`/api/projects/${projectId}/members`, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectMembersKey(projectId) });
    },
  });
}

export function useUpdateProjectMemberRole(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: { memberId: number; version: number; role: ProjectMemberRole }) =>
      api.patch<ProjectMember>(`/api/projects/${projectId}/members/${payload.memberId}`, {
        version: payload.version,
        role: payload.role,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectMembersKey(projectId) });
    },
  });
}

export function useRemoveProjectMember(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (memberId: number) =>
      api.delete<void>(`/api/projects/${projectId}/members/${memberId}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectMembersKey(projectId) });
    },
  });
}
