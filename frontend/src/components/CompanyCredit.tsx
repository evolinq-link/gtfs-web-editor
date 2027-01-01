import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { useI18n } from "../i18n/context";
import {
  COMPANY_CONTACT,
  COMPANY_SITE,
  companyUrl,
  isCompanyLinksEnabled,
  type CompanyPlacement,
} from "../lib/company";

/**
 * 開発・運営会社（株式会社EvoLiNQ）への導線。
 *
 * 画面の製品を会社のものと誤認させない。
 *   - トップページ … 会社の CTA まで含む（LandingPage 側で組む）
 *   - 認証・マニュアル・404 … カードの下に控えめなクレジット（`CompanyCredit`）
 *   - 作業画面 … 会社の邪魔をしない薄いフッタ（`AppFooter`）
 *
 * 外部サイトなので必ず新しいタブで開き、そのことを読み上げにも伝える。
 * 業務中のデータ編集を誤って失わないためでもある。
 *
 * `VITE_SHOW_COMPANY_LINKS=false` のときは会社への導線を出さない。
 * 著作権と第三者ライセンスの表示は設定にかかわらず残す。
 */

export function ExternalIcon({ className = "" }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      width="12"
      height="12"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`external-icon shrink-0 ${className}`}
    >
      <path d="M9.5 2.5h4v4M13.5 2.5 7.5 8.5M12 9.5v3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3" />
    </svg>
  );
}

interface ExternalLinkProps {
  href: string;
  className?: string;
  children: ReactNode;
}

export function ExternalLink({ href, className = "", children }: ExternalLinkProps) {
  const { t } = useI18n();
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener"
      className={`inline-flex items-center gap-1 ${className}`}
    >
      {children}
      <ExternalIcon />
      <span className="sr-only">{t("company.opensInNewTab")}</span>
    </a>
  );
}

/** 認証・マニュアル・404 のカード下に置く、控えめなクレジット。 */
export function CompanyCredit({ placement }: { placement: CompanyPlacement }) {
  const { t } = useI18n();
  if (!isCompanyLinksEnabled()) return null;
  return (
    <aside className="company-credit" aria-label={t("company.footerNav")}>
      <span className="company-credit-label">{t("company.providedBy")}</span>
      <ExternalLink
        href={companyUrl(COMPANY_SITE, placement)}
        className="company-credit-name"
      >
        {t("company.name")}
      </ExternalLink>
      <span aria-hidden="true" className="company-credit-sep" />
      <ExternalLink
        href={companyUrl(COMPANY_CONTACT, placement)}
        className="company-credit-link"
      >
        {t("company.contact")}
      </ExternalLink>
    </aside>
  );
}

/** 作業画面（AppShell）の最下部。細く・低コントラストにして作業を邪魔しない。 */
export function AppFooter() {
  const { t } = useI18n();
  const showCompany = isCompanyLinksEnabled();
  return (
    <footer className="app-footer">
      <div className="app-footer-inner mx-auto flex max-w-[100rem] flex-wrap items-center gap-x-4 gap-y-1 px-4 sm:px-6">
        <p>
          © 2026{" "}
          {showCompany ? (
            <ExternalLink
              href={companyUrl(COMPANY_SITE, "app-footer")}
              className="app-footer-company"
            >
              {t("company.name")}
            </ExternalLink>
          ) : (
            <span>{t("company.name")}</span>
          )}
        </p>
        <nav className="ml-auto flex items-center gap-4" aria-label={t("legal.footerNav")}>
          <Link to="/manual?doc=licenses" className="hover:underline">
            {t("legal.thirdPartyLicenses")}
          </Link>
          {showCompany && (
            <>
              <ExternalLink href={companyUrl(COMPANY_SITE, "app-footer")}>
                {t("company.about")}
              </ExternalLink>
              <ExternalLink href={companyUrl(COMPANY_CONTACT, "app-footer")}>
                {t("company.contact")}
              </ExternalLink>
            </>
          )}
        </nav>
      </div>
    </footer>
  );
}
