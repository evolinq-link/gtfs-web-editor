/**
 * 開発・運営会社（株式会社EvoLiNQ）への導線。**URL はここ 1 か所で持つ。**
 *
 * 外部リンクには UTM を付け、どの画面の導線から来たかを会社サイトの
 * アクセス解析で見分けられるようにする（`utm_content` = 置き場所）。
 */
export const COMPANY_SITE = "https://evolinq.link/";
export const COMPANY_CONTACT = "https://evolinq.link/contact-service";

/** 導線の置き場所。アクセス解析で効果を比べる単位。 */
export type CompanyPlacement =
  | "landing-header"
  | "landing-cta"
  | "landing-footer"
  | "auth"
  | "manual"
  | "not-found"
  | "app-footer"
  | "account-menu"
  | "feedback-menu";

export function companyUrl(base: string, placement: CompanyPlacement): string {
  const url = new URL(base);
  url.searchParams.set("utm_source", "gtfs-web-editor");
  url.searchParams.set("utm_medium", "referral");
  url.searchParams.set("utm_content", placement);
  return url.toString();
}

/**
 * 開発・運営会社へのリンクを表示するか。
 *
 * `VITE_SHOW_COMPANY_LINKS` が `false`（または 0 / off / no）のときだけ
 * 非表示にする。未設定は従来どおり表示する。著作権とライセンスの表示は
 * この設定にかかわらず残す。
 */
export function isCompanyLinksEnabled(
  value: string | undefined = import.meta.env.VITE_SHOW_COMPANY_LINKS,
): boolean {
  if (value === undefined || value.trim() === "") return true;
  return !["false", "0", "off", "no"].includes(value.trim().toLowerCase());
}
