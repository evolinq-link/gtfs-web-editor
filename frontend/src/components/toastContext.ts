import { createContext, useContext } from "react";

/**
 * トーストの Context と hook。
 *
 * コンポーネントと同じファイルに置くと、Vite の Fast Refresh が
 * 「コンポーネント以外も export している」ため無効になる。表示中の
 * トーストが編集ごとに消えると開発が煩わしいので分離している。
 */

export type ToastSeverity = "error" | "warning" | "success" | "info";

export interface ToastApi {
  /** 例外を渡すと lib/errors.ts の対応表に従って表示が決まる。 */
  showError: (error: unknown) => void;
  showSuccess: (title: string, message?: string) => void;
  dismiss: (id: number) => void;
}

export const ToastContext = createContext<ToastApi | null>(null);

export function useToast(): ToastApi {
  const context = useContext(ToastContext);
  if (context === null) {
    throw new Error("useToast は ToastProvider の内側で使ってください。");
  }
  return context;
}
