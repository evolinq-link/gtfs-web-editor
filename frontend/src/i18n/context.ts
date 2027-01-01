import { createContext, useContext } from "react";

import { en } from "./en";
import { ja } from "./ja";
import type { Messages } from "./ja";

/**
 * 多言語（日本語・英語 / UI 設計 1-11）。
 *
 * **外部の i18n ライブラリを入れない。** 必要なのは「キー → 文字列」と
 * 「値の差し込み」だけで、複数形や書式の規則は Intl が持っている。小さな
 * 実装にすれば**型で訳し漏れを止められる**（`en: Messages`）ほうが利点が大きい。
 *
 * 言語の決め方は 3 段。
 *   1. 利用者が選んだ値（localStorage）
 *   2. ブラウザの言語（`navigator.language`）
 *   3. 日本語（この製品は GTFS-JP を主対象にしている）
 *
 * `<html lang>` を必ず合わせる。読み上げと、ブラウザの翻訳機能の判断に効く。
 *
 * **サーバの表示名は翻訳しない。** テーブル名・列名・列挙値は spec が持ち、
 * `?lang=` を付けて取る（API 設計 6-10）。画面に写すと必ず乖離する。
 */

export type Lang = "ja" | "en";

const STORAGE_KEY = "gtfs-server.lang";
export const DICTIONARIES: Record<Lang, Messages> = { ja, en };

/** ネストしたキーの型（`"nav.overview"` のような文字列だけを許す）。 */
type Leaves<T> = T extends string
  ? []
  : { [K in keyof T & string]: [K, ...Leaves<T[K]>] }[keyof T & string];
type Join<T extends string[]> = T extends [infer F extends string]
  ? F
  : T extends [infer F extends string, ...infer R extends string[]]
    ? `${F}.${Join<R>}`
    : never;
export type MessageKey = Join<Leaves<Messages>>;

export function readLang(): Lang {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === "ja" || stored === "en") return stored;
  } catch {
    // localStorage が使えない環境（プライベートモード等）は既定に落とす
  }
  return typeof navigator !== "undefined" && navigator.language.startsWith("en") ? "en" : "ja";
}

export function lookup(messages: Messages, key: string): string {
  let current: unknown = messages;
  for (const part of key.split(".")) {
    if (typeof current !== "object" || current === null) return key;
    current = (current as Record<string, unknown>)[part];
  }
  // **キーが無ければキーそのものを返す。** 空欄にすると画面から語が消え、
  // 訳し漏れなのか仕様なのか分からなくなる
  return typeof current === "string" ? current : key;
}

export interface I18n {
  lang: Lang;
  setLang: (lang: Lang) => void;
  t: (key: MessageKey, params?: Record<string, string | number>) => string;
  /** 日付・数値の書式に渡すロケール。 */
  locale: string;
}

export const I18nContext = createContext<I18n | null>(null);

export function useI18n(): I18n {
  const context = useContext(I18nContext);
  if (context === null) {
    // Provider の外で使うのは組み立ての誤り。黙って既定言語で動かすと
    // 切り替えが効かない画面が残る
    throw new Error("I18nProvider の外で useI18n を呼んでいます");
  }
  return context;
}

/** 文字列だけ要るときの短縮。 */
export function useT(): I18n["t"] {
  return useI18n().t;
}
