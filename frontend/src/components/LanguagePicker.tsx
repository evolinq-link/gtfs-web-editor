import { useI18n } from "../i18n/context";
import type { Lang } from "../i18n/context";

/**
 * 言語の切り替え（UI 設計 1-11）。
 *
 * **ヘッダーに置く。** 設定画面の奥に隠すと、読めない言語のまま設定へ辿る
 * ことになる。選択は端末ごとに覚える（利用者ごとの好みで、共有する価値が薄い）。
 *
 * 表示は各言語の自称（日本語 / English）にする。「Japanese」と英語で書くより、
 * 読めない側の利用者にも自分の言語が見つけられる。
 */
const OPTIONS: { value: Lang; label: string }[] = [
  { value: "ja", label: "日本語" },
  { value: "en", label: "English" },
];

export function LanguagePicker() {
  const { lang, setLang, t } = useI18n();

  return (
    <label className="flex items-center gap-1 text-xs">
      <span className="sr-only">{t("common.language")}</span>
      <select
        value={lang}
        onChange={(event) => setLang(event.target.value as Lang)}
        title={t("common.language")}
        className="rounded border border-[var(--ui-border)] bg-[var(--ui-surface)] px-1 py-0.5 text-xs bg-[var(--ui-surface)]"
      >
        {OPTIONS.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}
