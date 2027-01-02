import { useEffect, useRef, useState } from "react";
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
  useParams,
} from "react-router-dom";

import {
  useCurrentUser,
  useLogout,
  useMe,
  usePermission,
} from "../features/auth/useAuth";
import { DatasetSwitcher } from "../features/datasets/DatasetSwitcher";
import { useI18n } from "../i18n/context";
import { COMPANY_SITE, companyUrl, isCompanyLinksEnabled } from "../lib/company";
import { feedbackFormUrl, feedbackIssueUrl } from "../lib/feedback";
import { PRODUCT_NAME } from "../lib/product";
import { useScrollTopOnNavigate } from "../lib/useScrollTopOnNavigate";
import type { MessageKey } from "../i18n/context";
import { Breadcrumbs } from "./Breadcrumbs";
import { AppFooter, ExternalIcon, ExternalLink } from "./CompanyCredit";
import { Icon } from "./Icon";
import { LanguagePicker } from "./LanguagePicker";
import { useToast } from "./toastContext";

/**
 * 画面骨格（UI 設計 4章）。
 *
 * ヘッダの Dataset セレクタ（`DatasetSwitcher`）は `/datasets/:ds/...` の
 * 配下だけに出す。**Dataset を跨いだ誤編集がこのシステム最大の事故**なので、
 * どのサブ画面にいても「今どの Dataset を編集しているか」が読めるように
 * ヘッダに固定する（設計書 UI 設計 4章。当初 M4 で先送りされていた）。
 *
 * ナビ項目は**権限フラグで出し入れする**。権限がないものは無効化ではなく
 * 非表示にする（UI 設計 1-5）。できない操作を見せても混乱を招くだけである。
 */

interface NavItem {
  to: string;
  /** 表示名は辞書のキーで持つ（多言語 / UI 設計 1-11）。 */
  label: MessageKey;
  /** 必要な権限。null なら認証済みなら誰でも。 */
  permission: "manage_users" | "manage_settings" | null;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/dashboard", label: "nav.dashboard", permission: null },
  { to: "/jobs", label: "nav.jobs", permission: null },
  { to: "/manual?doc=guide", label: "nav.manual", permission: null },
  { to: "/admin/users", label: "nav.users", permission: "manage_users" },
  // 国土数値情報の取り込み機能は一時的に非表示（要望対応）。
  // 復活させる場合はこの行を戻す（router.tsx側のルートも合わせて戻す）。
  // { to: "/admin/gis-layers", label: "nav.gisLayers", permission: "manage_settings" },
];


const TOP_LEVEL_LABELS: Record<string, string> = {
  "/dashboard": "プロジェクト",
  "/jobs": "処理",
  "/admin/users": "ユーザー管理",
  "/manual": "マニュアル",
  "/new": "新規 GTFS",
  "/account/password": "パスワード変更",
  "/account/mfa": "MFA 設定",
  "/account/routing": "経路探索 API キー",
};

/** Dataset / Project 配下は各レイアウトが名前付きパンくずを出す。 */
function AppBreadcrumbs({ pathname }: { pathname: string }) {
  if (pathname.startsWith("/datasets/") || pathname.startsWith("/projects/")) return null;
  const label =
    Object.entries(TOP_LEVEL_LABELS).find(([prefix]) => pathname.startsWith(prefix))?.[1] ??
    null;
  if (label === null) return null;
  return (
    <div className="mb-3">
      <Breadcrumbs
        items={
          pathname === "/dashboard"
            ? [{ label: "プロジェクト" }]
            : [{ label: "ホーム", to: "/dashboard" }, { label }]
        }
      />
    </div>
  );
}

export function AppShell() {
  const { t } = useI18n();
  const user = useCurrentUser();
  const me = useMe();
  const canManageUsers = usePermission("manage_users");
  const canManageSettings = usePermission("manage_settings");
  const logout = useLogout();
  const navigate = useNavigate();
  const location = useLocation();
  const toast = useToast();
  const [menuOpen, setMenuOpen] = useState(false);
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const feedbackRef = useRef<HTMLDivElement>(null);
  const accountRef = useRef<HTMLDivElement>(null);
  const accountButtonRef = useRef<HTMLButtonElement>(null);
  // `/datasets/:ds/...` の配下でだけ埋まる（React Router がルート階層全体の
  // params をマージするため、この祖先コンポーネントからでも読める）
  const { ds } = useParams<{ ds?: string }>();
  const queryDataset = new URLSearchParams(location.search).get("dataset");
  const currentDatasetId = ds
    ? Number(ds)
    : location.pathname.endsWith("/audit-log") && queryDataset
      ? Number(queryDataset)
      : null;
  const showCompanyLinks = isCompanyLinksEnabled();
  const feedbackFormHref = feedbackFormUrl();
  const feedbackIssueHref = feedbackIssueUrl();
  const hasFeedbackLinks = feedbackFormHref !== null || feedbackIssueHref !== null;

  // 画面を移ったら先頭から見せる（前の画面のスクロール位置を持ち込まない）
  useScrollTopOnNavigate();

  useEffect(() => {
    if (!feedbackOpen) return;
    const handlePointerDown = (event: PointerEvent) => {
      if (!feedbackRef.current?.contains(event.target as Node)) {
        setFeedbackOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setFeedbackOpen(false);
      }
    };
    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [feedbackOpen]);

  // **開いたメニューを残さない。** Esc とメニュー外クリックで閉じる。
  // 開いたままだと下の「列」ボタンなどに重なり、操作を妨げる。
  useEffect(() => {
    if (!menuOpen) return;
    const handlePointerDown = (event: PointerEvent) => {
      if (!accountRef.current?.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      setMenuOpen(false);
      accountButtonRef.current?.focus();
    };
    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown, true);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [menuOpen]);

  // ページ移動でも開きっぱなしにしない
  useEffect(() => {
    setMenuOpen(false);
  }, [location.pathname, location.search]);

  // 管理者・編集者が MFA 未設定なら、まず MFA 設定へ誘導する。
  // API 側でも特権操作は 403 になるため、画面だけ先回りする。
  useEffect(() => {
    if (me.data?.mfa_enrollment_required && location.pathname !== "/account/mfa") {
      void navigate("/account/mfa", { replace: true });
    }
  }, [me.data?.mfa_enrollment_required, location.pathname, navigate]);

  const visibleItems = NAV_ITEMS.filter((item) => {
    if (item.permission === null) return true;
    if (item.permission === "manage_users") return canManageUsers;
    if (item.permission === "manage_settings") return canManageSettings;
    return false;
  });

  const handleLogout = () => {
    logout.mutate(undefined, {
      onSettled: () => {
        void navigate("/login", { replace: true });
      },
      onError: (error) => toast.showError(error),
    });
  };

  return (
    <div className="app-shell min-h-screen bg-[var(--ui-surface-subtle)] text-[var(--ui-text)]">
      <header className="app-header border-b border-[var(--ui-border)] bg-[var(--ui-surface)] bg-[var(--ui-surface)]">
        <div className="app-header-inner mx-auto flex max-w-[100rem] flex-wrap items-center gap-3 px-4 py-3 sm:px-6">
          <Link to="/dashboard" className="brand flex shrink-0 items-center gap-2.5 text-sm font-semibold tracking-tight">
            <span className="brand-mark" aria-hidden="true">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                <rect x="5" y="3" width="14" height="16" rx="4" />
                <path d="M5 11h14M9 19l-2 3m8-3 2 3M9 7h6" />
                <path d="M8.5 15h.01m6.99 0h.01" strokeWidth="3" />
              </svg>
            </span>
            <span>{PRODUCT_NAME}</span>
            <span
              className="brand-beta"
              title="ベータ版です。機能や画面は予告なく変更される場合があります。"
            >
              Beta
            </span>
          </Link>

          <nav
            className="app-nav flex items-center gap-1"
            aria-label={t("nav.mainNav")}
          >
            {visibleItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={({ isActive }) =>
                  `rounded-lg px-3 py-2 text-sm whitespace-nowrap ${
                    isActive
                      ? "bg-[var(--ui-accent-soft)] font-semibold text-[var(--ui-accent)]"
                      : "text-[var(--ui-text-muted)] hover:bg-[var(--ui-surface-subtle)] dark:text-[var(--ui-disabled-text)]"
                  }`
                }
              >
                {t(item.label)}
              </NavLink>
            ))}
            {hasFeedbackLinks && (
              <div className="relative" ref={feedbackRef}>
                <button
                  type="button"
                  onClick={() => setFeedbackOpen((open) => !open)}
                  aria-expanded={feedbackOpen}
                  aria-haspopup="true"
                  className="flex items-center gap-1 rounded-lg px-3 py-2 text-sm whitespace-nowrap text-[var(--ui-text-muted)] hover:bg-[var(--ui-surface-subtle)] dark:text-[var(--ui-disabled-text)]"
                >
                  {t("nav.feedback")}
                  <Icon name="chevronDown" size={14} />
                </button>
                {feedbackOpen && (
                  <div className="absolute left-0 z-10 mt-2 w-64 rounded-md border border-[var(--ui-border)] bg-[var(--ui-surface)] py-1 shadow-md bg-[var(--ui-surface)]">
                    {feedbackFormHref && (
                      <a
                        href={feedbackFormHref}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={() => setFeedbackOpen(false)}
                        className="flex items-center gap-1.5 px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
                      >
                        <span>{t("nav.feedbackForm")}</span>
                        <ExternalIcon />
                        <span className="sr-only">{t("company.opensInNewTab")}</span>
                      </a>
                    )}
                    {feedbackIssueHref && (
                      <a
                        href={feedbackIssueHref}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={() => setFeedbackOpen(false)}
                        className="flex items-center gap-1.5 px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
                      >
                        <span>{t("nav.feedbackIssue")}</span>
                        <ExternalIcon />
                        <span className="sr-only">{t("company.opensInNewTab")}</span>
                      </a>
                    )}
                  </div>
                )}
              </div>
            )}
          </nav>

          {currentDatasetId !== null && (
            <div className="header-dataset min-w-0">
              <DatasetSwitcher datasetId={currentDatasetId} />
            </div>
          )}

          <div className="header-account ml-auto flex min-w-0 items-center gap-2">
            <LanguagePicker />
            {/* Job バッジ（UI 設計 1-8）は M4 で追加する */}
            <div className="relative" ref={accountRef}>
              <button
                ref={accountButtonRef}
                type="button"
                onClick={() => setMenuOpen((open) => !open)}
                aria-expanded={menuOpen}
                aria-haspopup="true"
                className="flex items-center gap-1.5 rounded px-2 py-1 text-sm hover:bg-[var(--ui-surface-subtle)]"
              >
                <span className="account-avatar" aria-hidden="true">{user?.username?.slice(0, 1).toUpperCase() ?? "…"}</span>
                <span className="max-w-28 truncate">{user?.username ?? "…"}</span>
                <Icon name="chevronDown" size={14} />
              </button>

              {menuOpen && (
                <div className="account-menu absolute right-0 z-30 mt-2 w-52 rounded-md border border-[var(--ui-border)] bg-[var(--ui-surface)] py-1 shadow-md bg-[var(--ui-surface)]">
                  <Link
                    to="/account/password"
                    onClick={() => setMenuOpen(false)}
                    className="block px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
                  >
                    {t("nav.changePassword")}
                  </Link>
                  <Link
                    to="/account/mfa"
                    onClick={() => setMenuOpen(false)}
                    className="block px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
                  >
                    {t("nav.mfaSettings")}
                  </Link>
                  <Link
                    to="/account/routing"
                    onClick={() => setMenuOpen(false)}
                    className="block px-3 py-1.5 text-sm hover:bg-[var(--ui-surface-subtle)]"
                  >
                    {t("nav.routingKey")}
                  </Link>
                  <button
                    type="button"
                    onClick={handleLogout}
                    disabled={logout.isPending}
                    className="block w-full px-3 py-1.5 text-left text-sm hover:bg-[var(--ui-surface-subtle)] disabled:opacity-50"
                  >
                    {logout.isPending ? t("nav.loggingOut") : t("nav.logout")}
                  </button>
                  {showCompanyLinks && (
                    <div className="account-menu-company">
                      <span>{t("company.providedBy")}</span>
                      <ExternalLink
                        href={companyUrl(COMPANY_SITE, "account-menu")}
                        className="font-medium text-[var(--ui-text-muted)] hover:text-[var(--ui-accent)]"
                      >
                        {t("company.name")}
                      </ExternalLink>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      </header>

      {/* 表は横に広いので、Dataset 配下では画面幅を広く使う */}
      <main className="workspace mx-auto max-w-[100rem] px-4 py-6 sm:px-6 sm:py-8">
        <AppBreadcrumbs pathname={location.pathname} />
        <Outlet />
      </main>

      <AppFooter />
    </div>
  );
}
