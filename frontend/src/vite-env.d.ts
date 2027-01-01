/// <reference types="vite/client" />

/**
 * ビルド時に埋め込む環境変数の型。
 *
 * 型を書かないと `import.meta.env.VITE_*` が `any` になり、値をそのまま
 * 渡す箇所で型検査が効かなくなる（eslint の no-unsafe-assignment）。
 */
interface ImportMetaEnv {
  /** 開発サーバの `/api` プロキシ先。 */
  readonly VITE_API_PROXY_TARGET?: string;
  /** 地図タイルの URL テンプレート（設計書 Q5）。 */
  readonly VITE_TILE_URL?: string;
  /** タイルの出典表記。**利用条件なので消さない。** */
  readonly VITE_TILE_ATTRIBUTION?: string;
  /** タイルが存在する最大ズーム。 */
  readonly VITE_TILE_MAX_ZOOM?: string;
  /** reCAPTCHA v2 のサイトキー（公開情報）。未設定なら画面に出さない。 */
  readonly VITE_RECAPTCHA_SITE_KEY?: string;
  /** 会社リンク（運営会社のクレジットと外部リンク）を出すか。既定 true。 */
  readonly VITE_SHOW_COMPANY_LINKS?: string;
  /** 不具合・要望フォーム（EvoLiNQ サイト側）の URL。未設定なら既存の問い合わせページ。 */
  readonly VITE_FEEDBACK_FORM_URL?: string;
  /** GitHub Issue の新規作成 URL。未設定ならメニューに表示しない。 */
  readonly VITE_FEEDBACK_ISSUE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
