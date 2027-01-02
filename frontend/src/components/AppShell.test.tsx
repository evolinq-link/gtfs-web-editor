import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../i18n/provider";
import { AppShell } from "./AppShell";

vi.mock("../features/auth/useAuth", () => ({
  useCurrentUser: () => ({ username: "editor" }),
  useLogout: () => ({ mutate: vi.fn(), isPending: false }),
  useMe: () => ({ data: undefined }),
  usePermission: () => false,
}));

vi.mock("./toastContext", () => ({
  useToast: () => ({ showError: vi.fn() }),
}));

function renderAppShell() {
  render(
    <I18nProvider>
      <MemoryRouter>
        <AppShell />
      </MemoryRouter>
    </I18nProvider>,
  );
}

function openAccountMenu() {
  renderAppShell();
  fireEvent.click(screen.getByRole("button", { name: /editor/ }));
}

function openFeedbackMenu() {
  fireEvent.click(screen.getByRole("button", { name: "不具合・要望の登録" }));
}

/** フッターにも同名のリンクがあるため、メニューのリンクだけを utm で見分ける。 */
function accountMenuCompanyLinks() {
  return screen
    .queryAllByRole("link", { name: /株式会社EvoLiNQ/ })
    .filter((link) => link.getAttribute("href")?.includes("account-menu"));
}

beforeEach(() => {
  window.localStorage.setItem("gtfs-server.lang", "ja");
  vi.stubGlobal("scrollTo", vi.fn());
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("アカウントメニュー", () => {
  it("Escape でメニューを閉じ、開くボタンへフォーカスを戻す", () => {
    openAccountMenu();
    const trigger = screen.getByRole("button", { name: /editor/ });
    expect(screen.getByRole("button", { name: "ログアウト" })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });

    expect(screen.queryByRole("button", { name: "ログアウト" })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("メニュー外をクリックすると閉じる", () => {
    openAccountMenu();
    expect(screen.getByRole("button", { name: "ログアウト" })).toBeInTheDocument();

    fireEvent.pointerDown(document.body);

    expect(screen.queryByRole("button", { name: "ログアウト" })).not.toBeInTheDocument();
  });
});

describe("アカウントメニューの会社リンク", () => {
  it("既定では表示する", () => {
    openAccountMenu();

    expect(accountMenuCompanyLinks()).toHaveLength(1);
  });

  it("false では隠し、メニューの他の項目は残す", () => {
    vi.stubEnv("VITE_SHOW_COMPANY_LINKS", "false");
    openAccountMenu();

    expect(accountMenuCompanyLinks()).toHaveLength(0);
    expect(screen.getByRole("button", { name: "ログアウト" })).toBeInTheDocument();
  });
});

describe("不具合・要望の登録メニュー", () => {
  it("メインナビから EvoLiNQ サイトのフォームと GitHub Issue を開ける", () => {
    renderAppShell();
    openFeedbackMenu();

    const formLink = screen.getByRole("link", { name: /EvoLiNQ サイトのフォーム/ });
    expect(formLink.getAttribute("href")).toContain("https://www.evolinq.link/gtfs-feedback");
    expect(formLink.getAttribute("href")).toContain("utm_content=feedback-menu");
    expect(formLink).toHaveAttribute("target", "_blank");
    expect(formLink).toHaveAttribute("rel", "noopener noreferrer");

    const issueLink = screen.getByRole("link", { name: /GitHub Issue/ });
    expect(issueLink).toHaveAttribute(
      "href",
      "https://github.com/evolinq-link/gtfs-web-editor/issues/new/choose",
    );
    expect(issueLink).toHaveAttribute("target", "_blank");
  });

  it("専用フォームの URL を環境変数で差し替えられる", () => {
    vi.stubEnv("VITE_FEEDBACK_FORM_URL", "https://evolinq.link/gtfs-feedback");
    renderAppShell();
    openFeedbackMenu();

    const formLink = screen.getByRole("link", { name: /EvoLiNQ サイトのフォーム/ });
    expect(formLink.getAttribute("href")).toContain("https://evolinq.link/gtfs-feedback");
  });

  it("GitHub Issue の URL を環境変数で差し替えられる", () => {
    vi.stubEnv(
      "VITE_FEEDBACK_ISSUE_URL",
      "https://github.com/example/repo/issues/new",
    );
    renderAppShell();
    openFeedbackMenu();

    const issueLink = screen.getByRole("link", { name: /GitHub Issue/ });
    expect(issueLink).toHaveAttribute(
      "href",
      "https://github.com/example/repo/issues/new",
    );
    expect(issueLink).toHaveAttribute("target", "_blank");
  });

  it("会社リンク非表示ではフォームを隠すが GitHub Issue は残る", () => {
    vi.stubEnv("VITE_SHOW_COMPANY_LINKS", "false");
    renderAppShell();
    openFeedbackMenu();

    expect(
      screen.queryByRole("link", { name: /EvoLiNQ サイトのフォーム/ }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /GitHub Issue/ })).toBeInTheDocument();
  });
});
