import { companyUrl, isCompanyLinksEnabled } from "./company";

/** EvoLiNQ サイト側の不具合・要望フォーム。 */
export const FEEDBACK_FORM_URL = "https://www.evolinq.link/gtfs-feedback";

/** GitHub Issue の作成ページ（テンプレート選択）。 */
export const FEEDBACK_ISSUE_URL =
  "https://github.com/evolinq-link/gtfs-web-editor/issues/new/choose";

function parseHttpUrl(value: string | undefined): URL | null {
  const trimmed = value?.trim();
  if (!trimmed) return null;
  try {
    const url = new URL(trimmed);
    return url.protocol === "https:" || url.protocol === "http:" ? url : null;
  } catch {
    return null;
  }
}

/**
 * EvoLiNQ サイト側の不具合・要望フォームの URL。
 *
 * `VITE_FEEDBACK_FORM_URL` が未設定・不正な値のときは EvoLiNQ サイトの
 * 専用フォームにフォールバックする。会社リンクを隠す設定
 * （`VITE_SHOW_COMPANY_LINKS=false`）では会社サイトへの導線なので null にする。
 */
export function feedbackFormUrl(
  value: string | undefined = import.meta.env.VITE_FEEDBACK_FORM_URL,
  showCompanyLinks: boolean = isCompanyLinksEnabled(),
): string | null {
  if (!showCompanyLinks) return null;
  const url = parseHttpUrl(value) ?? new URL(FEEDBACK_FORM_URL);
  return companyUrl(url.toString(), "feedback-menu");
}

/**
 * GitHub Issue の新規作成 URL。
 *
 * 既定はこのリポジトリの Issue 作成ページ（テンプレート選択）。
 * `VITE_FEEDBACK_ISSUE_URL` が設定されていればその URL を使う。
 */
export function feedbackIssueUrl(
  value: string | undefined = import.meta.env.VITE_FEEDBACK_ISSUE_URL,
): string {
  return parseHttpUrl(value)?.toString() ?? FEEDBACK_ISSUE_URL;
}
