import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import rehypeSlug from "rehype-slug";
import remarkGfm from "remark-gfm";
import type { Components } from "react-markdown";

import { CompanyCredit } from "../../components/CompanyCredit";
import { LanguagePicker } from "../../components/LanguagePicker";
import { BlockSkeleton } from "../../components/Skeleton";
import { PRODUCT_TITLE } from "../../lib/product";

/**
 * オンラインマニュアル（S-00 相当）。
 *
 * 正本は `public/manual/*.md`（画像は `public/manual/images/`）。ここを直接
 * 編集すれば、そのままビルドに含まれる。認証の有無に関わらず開けるよう、
 * ログイン画面と同じくルーティングの認証ガードの外に置く（router.tsx 参照）。
 */

interface ManualDoc {
  key: string;
  title: string;
  file: string;
}

const DEFAULT_DOC: ManualDoc = {
  key: "start",
  title: "利用開始ガイド（はじめての方向け）",
  file: "GTFS管理システム利用開始ガイド.md",
};

const DOCS: ManualDoc[] = [
  DEFAULT_DOC,
  {
    key: "guide",
    title: "取扱説明書（利用者向け）",
    file: "GTFS管理システム取扱説明書.md",
  },
  {
    key: "admin",
    title: "管理者向けガイド",
    file: "GTFS管理システム管理者向けガイド.md",
  },
  {
    key: "licenses",
    title: "第三者ライセンス",
    file: "third-party-licenses.md",
  },
];

function useManualDoc(file: string) {
  return useQuery({
    queryKey: ["manual", file],
    queryFn: async () => {
      const response = await fetch(`/manual/${encodeURIComponent(file)}`);
      if (!response.ok) throw new Error(`${response.status}`);
      return response.text();
    },
    staleTime: Infinity,
  });
}

const markdownComponents: Components = {
  h1: ({ children, id }) => (
    <h1 id={id} className="mt-8 scroll-mt-4 text-2xl font-bold first:mt-0">
      {children}
    </h1>
  ),
  h2: ({ children, id }) => (
    <h2
      id={id}
      className="mt-8 scroll-mt-4 border-b border-slate-200 pb-1.5 text-xl font-semibold dark:border-slate-800"
    >
      {children}
    </h2>
  ),
  h3: ({ children, id }) => (
    <h3 id={id} className="mt-6 scroll-mt-4 text-lg font-semibold">
      {children}
    </h3>
  ),
  h4: ({ children, id }) => (
    <h4 id={id} className="mt-4 scroll-mt-4 text-base font-semibold">
      {children}
    </h4>
  ),
  p: ({ children }) => <p className="mt-3 break-words text-base leading-7">{children}</p>,
  ul: ({ children }) => <ul className="mt-3 list-disc space-y-1.5 pl-5 text-base">{children}</ul>,
  ol: ({ children }) => <ol className="mt-3 list-decimal space-y-1.5 pl-5 text-base">{children}</ol>,
  li: ({ children }) => <li className="break-words leading-7">{children}</li>,
  a: ({ children, href }) => (
    <a
      href={href}
      className="break-words text-sky-700 underline hover:no-underline dark:text-sky-400"
    >
      {children}
    </a>
  ),
  hr: () => <hr className="my-8 border-slate-200 dark:border-slate-800" />,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  code: ({ children }) => (
    <code className="break-words whitespace-pre-wrap rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.9em] dark:bg-slate-800">
      {children}
    </code>
  ),
  blockquote: ({ children }) => (
    <blockquote className="mt-3 rounded-r border-l-4 border-slate-300 bg-slate-50 px-3 py-2 text-sm leading-relaxed text-slate-600 [&>p]:mt-0 [&>p+p]:mt-2 [&_ul]:mt-1 [&_ol]:mt-1 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-400">
      {children}
    </blockquote>
  ),
  img: ({ src, alt }) => (
    <img
      src={typeof src === "string" ? src : undefined}
      alt={alt ?? ""}
      loading="lazy"
      className="mt-3 h-auto max-w-full rounded border border-slate-200 dark:border-slate-800"
    />
  ),
  table: ({ children }) => (
    <div className="mt-3 overflow-x-auto">
      <table className="w-full min-w-[32rem] border-collapse text-sm sm:text-base">
        {children}
      </table>
    </div>
  ),
  thead: ({ children }) => (
    <thead className="border-b border-slate-300 bg-slate-50 text-left dark:border-slate-700 dark:bg-slate-900">
      {children}
    </thead>
  ),
  th: ({ children }) => <th className="px-2.5 py-2 align-top font-medium">{children}</th>,
  td: ({ children }) => (
    <td className="break-words border-t border-slate-100 px-2.5 py-2 align-top dark:border-slate-800">
      {children}
    </td>
  ),
};

function ManualBody({ file }: { file: string }) {
  const doc = useManualDoc(file);

  if (doc.isPending) {
    return (
      <div className="mt-6">
        <BlockSkeleton lines={8} label="マニュアルを読み込み中…" />
      </div>
    );
  }

  if (doc.isError) {
    return (
      <p className="mt-6 text-sm text-rose-700 dark:text-rose-400">
        マニュアルを読み込めませんでした。時間をおいて再度お試しください。
      </p>
    );
  }

  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      rehypePlugins={[rehypeSlug]}
      components={markdownComponents}
    >
      {doc.data}
    </ReactMarkdown>
  );
}

export function ManualPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const activeKey = DOCS.some((doc) => doc.key === searchParams.get("doc"))
    ? (searchParams.get("doc") as string)
    : DEFAULT_DOC.key;
  const activeDoc = DOCS.find((doc) => doc.key === activeKey) ?? DEFAULT_DOC;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <header className="border-b border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <div className="mx-auto flex min-h-12 max-w-3xl flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2">
          <span className="min-w-0 text-sm font-semibold tracking-tight">
            <span className="hidden sm:inline">{PRODUCT_TITLE} — </span>
            オンラインマニュアル
          </span>
          <div className="ml-auto flex items-center gap-3">
            <LanguagePicker />
            <Link
              to="/"
              className="whitespace-nowrap text-sm text-sky-700 hover:underline dark:text-sky-400"
            >
              トップへ戻る
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-3xl px-4 py-6">
        <nav className="flex flex-wrap gap-2" aria-label="マニュアルの選択">
          {DOCS.map((doc) => (
            <button
              key={doc.key}
              type="button"
              onClick={() => setSearchParams({ doc: doc.key })}
              className={`rounded px-3 py-1.5 text-sm ${
                doc.key === activeKey
                  ? "bg-sky-600 font-medium text-white"
                  : "border border-slate-300 text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-400 dark:hover:bg-slate-800"
              }`}
            >
              {doc.title}
            </button>
          ))}
        </nav>

        <article className="mt-4 rounded-lg border border-slate-200 bg-white px-4 py-4 sm:px-5 dark:border-slate-800 dark:bg-slate-900">
          <ManualBody key={activeDoc.file} file={activeDoc.file} />
        </article>
      </main>

      <footer className="manual-footer mx-auto max-w-3xl px-4 pb-10">
        <CompanyCredit placement="manual" />
      </footer>
    </div>
  );
}

export default ManualPage;
