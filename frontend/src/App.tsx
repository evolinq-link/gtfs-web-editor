import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { ToastProvider } from "./components/Toast";
import { I18nProvider } from "./i18n/provider";
import { AppRouter } from "./router";

/**
 * アプリのルート。
 *
 * サーバ状態は TanStack Query に集約する（UI 設計 17-1）。Redux は使わない。
 * サーバ状態が支配的で、Query がキャッシュ・再取得・無効化を担うため、
 * 別のグローバルストアを置くと二重管理になる。
 */

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // 認証・権限エラーを自動リトライしない。無駄な再試行になるだけで、
      // レート制限にも当たりやすくなる。
      retry: (failureCount, error) => {
        const status = (error as { status?: number }).status;
        if (status !== undefined && status >= 400 && status < 500) return false;
        return failureCount < 2;
      },
      staleTime: 30_000,
      refetchOnWindowFocus: false,
    },
    mutations: {
      // 更新系はリトライしない。二重に適用される危険がある。
      retry: false,
    },
  },
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      {/* 言語は最上位。**表示名はサーバからも来る**（spec の ?lang=）ので、
          取得の層より外に置く（UI 設計 1-11） */}
      <I18nProvider>
        <ToastProvider>
          <AppRouter />
        </ToastProvider>
      </I18nProvider>
    </QueryClientProvider>
  );
}
