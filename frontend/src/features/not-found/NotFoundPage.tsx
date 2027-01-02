import { Link, useLocation } from "react-router-dom";

import { CompanyCredit } from "../../components/CompanyCredit";
import { PublicLanguagePicker } from "../../components/PublicLanguagePicker";
import { PRODUCT_NAME, PRODUCT_STAGE } from "../../lib/product";

/**
 * 404 ページ。**黙ってトップへ飛ばさない。**
 *
 * リンク切れや誤った URL を開いたとき、なぜ目的の画面が出ないのかを伝え、
 * 戻り先（トップ・マニュアル）を選べるようにする。
 */
export function NotFoundPage() {
  const location = useLocation();

  return (
    <div className="relative flex min-h-screen items-center justify-center bg-[var(--ui-surface-subtle)] px-4 text-[var(--ui-text)]">
      <PublicLanguagePicker />
      <div className="w-full max-w-md text-center">
        <p className="text-sm font-semibold tracking-widest text-[var(--ui-accent)]">
          404
        </p>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight">
          ページが見つかりません
        </h1>
        <p className="mt-3 text-sm text-[var(--ui-text-muted)]">
          お探しのページは存在しないか、移動した可能性があります。
        </p>
        <p className="mt-2 break-all rounded bg-[var(--state-neutral-bg)] px-2 py-1 font-mono text-xs text-[var(--ui-text-muted)] bg-[var(--ui-surface)] dark:text-[var(--ui-disabled-text)]">
          {location.pathname}
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-2">
          <Link
            to="/"
            className="rounded bg-[var(--ui-accent)] px-4 py-2 text-sm font-medium text-white hover:bg-[var(--ui-accent)]"
          >
            トップページへ
          </Link>
          <Link
            to="/manual"
            className="rounded border border-[var(--ui-border)] px-4 py-2 text-sm font-medium hover:bg-[var(--state-neutral-bg)]"
          >
            マニュアルを見る
          </Link>
        </div>
        <p className="mt-8 text-xs text-[var(--ui-disabled-text)]">
          {PRODUCT_NAME}（{PRODUCT_STAGE}）
        </p>
        <CompanyCredit placement="not-found" />
      </div>
    </div>
  );
}
