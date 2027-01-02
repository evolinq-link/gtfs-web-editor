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
      className="mt-8 scroll-mt-4 border-b border-[var(--ui-border)] pb-1.5 text-xl font-semibold"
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
      className="break-words text-[var(--ui-accent)] underline hover:no-underline"
    >
      {children}
    </a>
  ),
  hr: () => <hr className="my-8 border-[var(--ui-border)]" />,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  code: ({ children }) => (
    <code className="break-words whitespace-pre-wrap rounded bg-[var(--state-neutral-bg)] px-1 py-0.5 font-mono text-[0.9em] bg-[var(--ui-surface-subtle)]">
      {children}
    </code>
  ),
  blockquote: ({ children }) => (
    <blockquote className="mt-3 rounded-r border-l-4 border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-sm leading-relaxed text-[var(--ui-text-muted)] [&>p]:mt-0 [&>p+p]:mt-2 [&_ul]:mt-1 [&_ol]:mt-1 bg-[var(--ui-surface)] dark:text-[var(--ui-disabled-text)]">
      {children}
    </blockquote>
  ),
  img: ({ src, alt }) => (
    <img
      src={typeof src === "string" ? src : undefined}
      alt={alt ?? ""}
      loading="lazy"
      className="mt-3 h-auto max-w-full rounded border border-[var(--ui-border)]"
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
    <thead className="border-b border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] text-left bg-[var(--ui-surface)]">
      {children}
    </thead>
  ),
  th: ({ children }) => <th className="px-2.5 py-2 align-top font-medium">{children}</th>,
  td: ({ children }) => (
    <td className="break-words border-t border-[var(--ui-border)] px-2.5 py-2 align-top">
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
      <p className="mt-6 text-sm text-[var(--state-error-text)]">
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
    <div className="min-h-screen bg-[var(--ui-surface-subtle)] text-[var(--ui-text)]">
      <header className="border-b border-[var(--ui-border)] bg-[var(--ui-surface)] bg-[var(--ui-surface)]">
        <div className="mx-auto flex min-h-12 max-w-3xl flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2">
          <span className="min-w-0 text-sm font-semibold tracking-tight">
            <span className="hidden sm:inline">{PRODUCT_TITLE} — </span>
            オンラインマニュアル
          </span>
          <div className="ml-auto flex items-center gap-3">
            <LanguagePicker />
            <Link
              to="/"
              className="whitespace-nowrap text-sm text-[var(--ui-accent)] hover:underline"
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
                  ? "bg-[var(--ui-accent)] font-medium text-white"
                  : "border border-[var(--ui-border)] text-[var(--ui-text-muted)] hover:bg-[var(--ui-surface-subtle)] dark:text-[var(--ui-disabled-text)]"
              }`}
            >
              {doc.title}
            </button>
          ))}
        </nav>

        <article className="mt-4 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-4 py-4 sm:px-5 bg-[var(--ui-surface)]">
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
