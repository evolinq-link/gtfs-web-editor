import { Link } from "react-router-dom";

import { ExternalLink } from "../../components/CompanyCredit";
import { LanguagePicker } from "../../components/LanguagePicker";
import {
  COMPANY_CONTACT,
  COMPANY_SITE,
  companyUrl,
  isCompanyLinksEnabled,
} from "../../lib/company";
import { PRODUCT_NAME, PRODUCT_STAGE } from "../../lib/product";

interface Feature {
  title: string;
  description: string;
  image: string;
  alt: string;
}

const FEATURES: Feature[] = [
  {
    title: "データ取り込み",
    description:
      "ZIP ファイル、URL 指定、GTFS データリポジトリからの取り込みに対応。取り込み中も進捗を表示し、画面を離れても処理は続きます。",
    image: "/manual/images/wizard-source.png",
    alt: "取り込み元を選ぶ画面",
  },
  {
    title: "テーブル閲覧・編集",
    description:
      "主要な GTFS テーブルを表形式で閲覧・編集できます。絞り込み・並び替え・検索は URL に残るので、ブラウザの戻る・進むでも同じ条件に戻れます。",
    image: "/manual/images/table-stops.png",
    alt: "停留所テーブルの編集画面",
  },
  {
    title: "地図・形状編集",
    description:
      "停留所と路線を地図で確認し、形状は頂点単位で編集できます。経路探索で道路に沿わせることも可能です。",
    image: "/manual/images/shape-editor.png",
    alt: "形状編集画面",
  },
  {
    title: "品質チェック",
    description:
      "GTFS-JP および国際標準に基づく自動検証。エラーや警告を一覧し、該当行へ直接移動して修正できます。",
    image: "/manual/images/validation.png",
    alt: "品質チェック画面",
  },
  {
    title: "出力・エクスポート",
    description:
      "編集したデータを GTFS 形式で出力。元のファイル構造と未知の列も保ち、版や提出先に合わせて選べます。",
    image: "/manual/images/export.png",
    alt: "出力画面",
  },
  {
    title: "住民向け時刻表",
    description:
      "停留所時刻表やマイ時刻表を PDF / Excel で作成できます。運行日・改正日の表示にも対応しています。",
    image: "/manual/images/stop-timetable.png",
    alt: "バス停時刻表画面",
  },
];

/**
 * ランディングページ
 *
 * サービス未ログイン時のエントリーポイント。
 * ログインせずに機能と画面を確認できるよう、実際の画面キャプチャを載せる。
 * ログイン済みかどうかの判定・リダイレクトは router.tsx の
 * RedirectIfAuthenticated が担う（このページ自体は常に未ログイン状態で表示される）。
 */
export function LandingPage() {
  const showCompanyLinks = isCompanyLinksEnabled();
  return (
    <div className="landing-page min-h-screen bg-white text-slate-900 dark:bg-slate-900 dark:text-slate-100">
      <div className="mx-auto max-w-6xl px-5 py-6 sm:px-8">
        <header className="flex flex-wrap items-center gap-3">
          <Link to="/" className="flex items-center gap-2 text-sm font-semibold tracking-tight">
            <span>{PRODUCT_NAME}</span>
            <span className="rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-medium text-sky-800 dark:bg-sky-950 dark:text-sky-300">
              {PRODUCT_STAGE}
            </span>
          </Link>
          <div className="ml-auto flex items-center gap-4">
            {showCompanyLinks && (
              <ExternalLink
                href={companyUrl(COMPANY_SITE, "landing-header")}
                className="landing-header-company text-sm text-slate-600 hover:text-sky-700 dark:text-slate-300 dark:hover:text-sky-300"
              >
                運営会社
              </ExternalLink>
            )}
            <LanguagePicker />
          </div>
        </header>

        <section className="landing-hero py-12 text-center sm:py-16">
          <h1 className="mb-4 text-3xl font-bold tracking-tight text-slate-900 sm:text-5xl dark:text-slate-100">
            {PRODUCT_NAME}
          </h1>
          <p className="mx-auto mb-6 max-w-2xl text-lg text-slate-600 dark:text-slate-300">
            公共交通情報を効率的に管理・閲覧・編集する Web システム。
            GTFS-JP 第4.0版（GTFS Static）と国際標準 GTFS の取り込みから検証・編集・出力までを一貫して扱えます。
          </p>
          <div className="flex flex-wrap justify-center gap-3">
            <Link
              to="/signup"
              className="rounded bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700"
            >
              新規登録
            </Link>
            <Link
              to="/login"
              className="rounded border border-sky-600 px-4 py-2 text-sm font-medium text-sky-700 hover:bg-sky-50 dark:border-sky-400 dark:text-sky-400 dark:hover:bg-sky-900"
            >
              ログイン
            </Link>
            <Link
              to="/manual?doc=start"
              className="rounded border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              利用開始ガイド
            </Link>
          </div>
          <figure className="mx-auto mt-10 max-w-4xl">
            <img
              src="/manual/images/dashboard.png"
              alt="ダッシュボード画面の例"
              className="w-full rounded-xl border border-slate-200 shadow-sm dark:border-slate-700"
            />
            <figcaption className="mt-2 text-xs text-slate-500 dark:text-slate-400">
              画面例: ダッシュボード（プロジェクトと Dataset の一覧）
            </figcaption>
          </figure>
        </section>

        <section className="landing-section mb-12">
          <h2 className="mb-4 text-2xl font-semibold text-slate-900 dark:text-slate-100">
            GTFS とは
          </h2>
          <p className="mb-4 text-slate-600 dark:text-slate-300">
            GTFS（General Transit Feed Specification）は、公共交通機関の時刻表、運賃、位置情報を共有するためのオープンデータフォーマットです。停留所の位置情報、路線構造、運行スケジュールなどを含み、Google マップなどのナビゲーションサービスで広く利用されています。
          </p>
          <p className="mb-4 text-slate-600 dark:text-slate-300">
            このシステムは GTFS-JP（日本語版 GTFS）および国際標準 GTFS に対応し、データの取り込みから検証、編集、出力までを一貫してサポートします。
          </p>
          <p className="rounded border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
            <strong>現在の対応範囲:</strong>{" "}
            GTFS-JP 第4.0版の GTFS Static 基本17ファイルを検証・編集・出力できます。Fares V2・Flex は原本保持のみ、GTFS Realtime（M9）は未対応、GBFS は対象外です。
          </p>
        </section>

        <section className="landing-section mb-12">
          <h2 className="mb-6 text-2xl font-semibold text-slate-900 dark:text-slate-100">
            主な機能
          </h2>
          <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((feature) => (
              <article
                key={feature.title}
                className="feature-card overflow-hidden rounded-2xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-950"
              >
                <img
                  src={feature.image}
                  alt={feature.alt}
                  decoding="async"
                  className="aspect-[16/10] w-full border-b border-slate-100 object-cover object-top dark:border-slate-800"
                />
                <div className="p-5">
                  <h3 className="mb-2 font-semibold text-slate-900 dark:text-slate-100">
                    {feature.title}
                  </h3>
                  <p className="text-sm text-slate-600 dark:text-slate-300">
                    {feature.description}
                  </p>
                </div>
              </article>
            ))}
          </div>
          <p className="mt-4 text-sm text-slate-500 dark:text-slate-400">
            そのほか、運賃ゾーン・改正差分・読み仮名・監査ログなども利用できます。詳しくは
            <Link
              to="/manual"
              className="mx-1 text-sky-700 underline dark:text-sky-400"
            >
              オンラインマニュアル
            </Link>
            をご覧ください。
          </p>
        </section>

        <section className="landing-section mb-12">
          <h2 className="mb-4 text-2xl font-semibold text-slate-900 dark:text-slate-100">
            ご利用までの流れ
          </h2>
          <ol className="list-inside list-decimal space-y-2 text-slate-600 dark:text-slate-300">
            <li>
              「新規登録」からメールアドレスで登録します（管理者がアカウントを用意する場合もあります）
            </li>
            <li>ログインすると、あなたの組織のプロジェクトが用意されています</li>
            <li>「+ 新規 GTFS」で、ダイヤ改正 1 回分の Dataset を作成します</li>
            <li>
              お手元の GTFS を取り込みます（ZIP・URL・GTFS データリポジトリ）。無ければ表から作り始められます
            </li>
            <li>データを閲覧・編集し、品質チェックで指摘を直します</li>
            <li>GTFS 形式で出力して、配信・提出します</li>
          </ol>
        </section>

        <section className="landing-section mb-12 rounded-2xl border border-amber-200 bg-amber-50 p-5 text-amber-950 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-100">
          <h2 className="text-lg font-semibold">ベータ版について</h2>
          <p className="mt-2 text-sm leading-relaxed">
            現在「{PRODUCT_NAME}」は {PRODUCT_STAGE} 版として公開しています。機能や画面、データ形式は予告なく変更される場合があります。大切なデータは、手元にもバックアップを残したうえでご利用ください。
          </p>
        </section>

        {showCompanyLinks && (
        <section className="company-cta mb-12" aria-labelledby="company-cta-title">
          <svg
            className="company-cta-route"
            aria-hidden="true"
            viewBox="0 0 480 160"
            fill="none"
            preserveAspectRatio="xMaxYMid slice"
          >
            <path d="M-10 120 H150 Q180 120 190 90 L210 40 Q220 20 250 20 H490" />
            <path d="M-10 140 H260 Q290 140 300 110 L310 80 Q320 60 350 60 H490" />
            <circle cx="90" cy="120" r="6" />
            <circle cx="250" cy="20" r="6" />
            <circle cx="380" cy="20" r="6" />
            <circle cx="200" cy="140" r="6" />
            <circle cx="430" cy="60" r="6" />
          </svg>
          <div className="relative grid gap-8 md:grid-cols-[1fr_auto] md:items-end">
            <div>
              <p className="company-cta-eyebrow">開発・運営</p>
              <h2 id="company-cta-title" className="company-cta-title">
                GTFS データの整備・活用を、
                <br />
                私たちと一緒に。
              </h2>
              <p className="company-cta-body">
                {PRODUCT_NAME} は、富山の IT 企業・株式会社EvoLiNQ が開発・運営しています。
                GTFS データの作成や更新、既存システムとの連携、データを活かした情報発信など、
                公共交通の DX についてお気軽にご相談ください。
              </p>
            </div>
            <div className="flex flex-col gap-3 sm:flex-row md:flex-col">
              <ExternalLink
                href={companyUrl(COMPANY_CONTACT, "landing-cta")}
                className="company-cta-primary"
              >
                無料で相談する
              </ExternalLink>
              <ExternalLink
                href={companyUrl(COMPANY_SITE, "landing-cta")}
                className="company-cta-secondary"
              >
                株式会社EvoLiNQについて
              </ExternalLink>
            </div>
          </div>
        </section>
        )}

        <footer className="landing-footer border-t border-slate-200 pt-10 pb-8 text-sm text-slate-500 dark:border-slate-800 dark:text-slate-400">
          <div className="grid gap-8 sm:grid-cols-2">
            <div>
              <p className="font-semibold text-slate-900 dark:text-slate-100">
                {PRODUCT_NAME}
              </p>
              <p className="mt-2 max-w-sm leading-relaxed">
                GTFS-JP 第4.0版（GTFS Static）と国際標準 GTFS の取り込みから検証・編集・出力までを一貫して扱える Web システム。
              </p>
              <nav className="mt-4 flex flex-wrap gap-x-5 gap-y-2" aria-label="サービス">
                <Link to="/signup" className="hover:text-sky-700 dark:hover:text-sky-300">
                  新規登録
                </Link>
                <Link to="/login" className="hover:text-sky-700 dark:hover:text-sky-300">
                  ログイン
                </Link>
                <Link to="/manual" className="hover:text-sky-700 dark:hover:text-sky-300">
                  マニュアル
                </Link>
                <Link
                  to="/manual?doc=licenses"
                  className="hover:text-sky-700 dark:hover:text-sky-300"
                >
                  第三者ライセンス
                </Link>
              </nav>
            </div>
            {showCompanyLinks && (
              <div className="sm:justify-self-end">
                <p className="text-xs font-semibold tracking-widest text-slate-400 dark:text-slate-500">
                  運営会社
                </p>
                <ExternalLink
                  href={companyUrl(COMPANY_SITE, "landing-footer")}
                  className="mt-2 text-base font-semibold text-slate-900 hover:text-sky-700 dark:text-slate-100 dark:hover:text-sky-300"
                >
                  株式会社EvoLiNQ
                </ExternalLink>
                <p className="mt-1">富山の IT・DX 支援・システム開発</p>
                <ExternalLink
                  href={companyUrl(COMPANY_CONTACT, "landing-footer")}
                  className="mt-3 text-sky-700 hover:underline dark:text-sky-400"
                >
                  お問い合わせ・ご相談
                </ExternalLink>
              </div>
            )}
          </div>
          <p className="mt-8 border-t border-slate-200 pt-6 text-xs dark:border-slate-800">
            © 2026 株式会社EvoLiNQ · {PRODUCT_NAME} は Apache License 2.0 で公開しています。
          </p>
        </footer>
      </div>
    </div>
  );
}
