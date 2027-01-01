import { useCallback, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";

import { DICTIONARIES, I18nContext, lookup, readLang } from "./context";
import type { I18n, Lang } from "./context";

const STORAGE_KEY = "gtfs-server.lang";

/**
 * 言語の提供（UI 設計 1-11）。`context.ts` に理由と規則を書いた。
 *
 * このファイルはコンポーネントだけを持つ（Fast Refresh の制約）。
 */
export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(readLang);

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  const setLang = useCallback((next: Lang) => {
    setLangState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // 覚えられないだけで、切り替えそのものは効く
    }
  }, []);

  const value = useMemo<I18n>(() => {
    const messages = DICTIONARIES[lang];
    return {
      lang,
      setLang,
      locale: lang === "en" ? "en" : "ja-JP",
      t: (key, params) => {
        const text = lookup(messages, key);
        if (!params) return text;
        return text.replace(/\{(\w+)\}/g, (whole, name: string) =>
          name in params ? String(params[name]) : whole,
        );
      },
    };
  }, [lang, setLang]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}
