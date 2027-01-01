import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";

import { I18nProvider } from "../../i18n/provider";
import { LoginPage } from "./LoginPage";
import { rememberLoginIdentifier } from "./rememberedIdentity";

afterEach(() => {
  window.localStorage.clear();
});

describe("LoginPage", () => {
  it("保持したユーザー名を初期表示し、送信できない理由を出す", () => {
    rememberLoginIdentifier("saved-user");
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    render(
      <QueryClientProvider client={client}>
        <I18nProvider>
          <MemoryRouter>
            <LoginPage />
          </MemoryRouter>
        </I18nProvider>
      </QueryClientProvider>,
    );

    const input = screen.getByLabelText("ユーザー名またはメールアドレス");
    expect((input as HTMLInputElement).value).toBe("saved-user");
    const button = screen.getByRole("button", { name: "ログイン" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("status").textContent).toContain("パスワードを入力するとログインできます");
  });
});
