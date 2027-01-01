import type { Page, Project } from "../../api/types";

/**
 * 「Free プランの 1 人利用者」の画面（プロジェクトを意識させない）にする Project。
 *
 * 所属 Project がちょうど 1 件、かつ Free プランならその Project を返す。
 * **プロジェクトを管理できる人（システム管理者）は対象にしない。** システム全体で
 * Project が 1 件・Free のとき、管理者まで 1 人利用者の画面に送られ、プランの
 * 表示と変更の入口が隠れていた。
 */
export function soloFreeProject(
  page: Page<Project> | undefined,
  canManageProjects: boolean,
): Project | null {
  if (canManageProjects || !page || page.total !== 1) return null;
  const only = page.items[0];
  return only?.plan === "free" ? only : null;
}
