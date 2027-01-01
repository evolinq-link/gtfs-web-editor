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
    <div className="relative flex min-h-screen items-center justify-center bg-slate-50 px-4 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <PublicLanguagePicker />
      <div className="w-full max-w-md text-center">
        <p className="text-sm font-semibold tracking-widest text-sky-700 dark:text-sky-400">
          404
        </p>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight">
          ページが見つかりません
        </h1>
        <p className="mt-3 text-sm text-slate-600 dark:text-slate-400">
          お探しのページは存在しないか、移動した可能性があります。
        </p>
        <p className="mt-2 break-all rounded bg-slate-100 px-2 py-1 font-mono text-xs text-slate-500 dark:bg-slate-900 dark:text-slate-400">
          {location.pathname}
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-2">
          <Link
            to="/"
            className="rounded bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700"
          >
            トップページへ
          </Link>
          <Link
            to="/manual"
            className="rounded border border-slate-300 px-4 py-2 text-sm font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            マニュアルを見る
          </Link>
        </div>
        <p className="mt-8 text-xs text-slate-400">
          {PRODUCT_NAME}（{PRODUCT_STAGE}）
        </p>
        <CompanyCredit placement="not-found" />
      </div>
    </div>
  );
}
