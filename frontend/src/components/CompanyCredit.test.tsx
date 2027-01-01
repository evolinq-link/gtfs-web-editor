import type { ReactNode } from "react";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LandingPage } from "../features/landing/LandingPage";
import { I18nProvider } from "../i18n/provider";
import { AppFooter, CompanyCredit } from "./CompanyCredit";

function renderWithProviders(ui: ReactNode) {
  return render(
    <I18nProvider>
      <MemoryRouter>{ui}</MemoryRouter>
    </I18nProvider>,
  );
}

beforeEach(() => {
  window.localStorage.setItem("gtfs-server.lang", "ja");
});

afterEach(() => {
  vi.unstubAllEnvs();
  window.localStorage.clear();
});

describe("会社リンクの表示設定", () => {
  it("既定では会社クレジットとフッターの会社リンクを表示する", () => {
    renderWithProviders(
      <>
        <CompanyCredit placement="auth" />
        <AppFooter />
      </>,
    );

    expect(screen.getByRole("complementary")).toBeInTheDocument();
    const companyLinks = screen.getAllByRole("link", { name: /株式会社EvoLiNQ/ });
    expect(companyLinks.length).toBeGreaterThan(0);
    for (const link of companyLinks) {
      expect(link.getAttribute("href")).toContain("evolinq.link");
    }
    expect(
      screen.getByRole("link", { name: /運営会社/ }).getAttribute("href"),
    ).toContain("evolinq.link");
  });

  it("false では会社クレジットと会社リンクを隠し、著作権とライセンスは残す", () => {
    vi.stubEnv("VITE_SHOW_COMPANY_LINKS", "false");
    renderWithProviders(
      <>
        <CompanyCredit placement="auth" />
        <AppFooter />
      </>,
    );

    expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
    expect(screen.queryByText("開発・運営")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /株式会社EvoLiNQ/ }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /運営会社/ })).not.toBeInTheDocument();
    expect(screen.getByText(/© 2026/)).toBeInTheDocument();
    expect(screen.getByText("株式会社EvoLiNQ")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "第三者ライセンス" }).getAttribute("href"),
    ).toBe("/manual?doc=licenses");
  });

  it("トップページは false で会社の見出し・文章・リンクを隠す", () => {
    vi.stubEnv("VITE_SHOW_COMPANY_LINKS", "false");
    renderWithProviders(<LandingPage />);

    expect(screen.queryByText("運営会社")).not.toBeInTheDocument();
    expect(screen.queryByText("開発・運営")).not.toBeInTheDocument();
    expect(screen.queryByText(/私たちと一緒に/)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /EvoLiNQ/ })).not.toBeInTheDocument();
    expect(screen.getByText(/© 2026 株式会社EvoLiNQ/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "第三者ライセンス" }).getAttribute("href"),
    ).toBe("/manual?doc=licenses");
  });

  it("トップページは既定で会社の導線を表示する", () => {
    renderWithProviders(<LandingPage />);

    expect(screen.getAllByText("運営会社").length).toBeGreaterThan(0);
    expect(screen.getByText("開発・運営")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /無料で相談する/ }).getAttribute("href"),
    ).toContain("evolinq.link");
  });
});
