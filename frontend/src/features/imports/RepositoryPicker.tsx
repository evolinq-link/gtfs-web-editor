import { useState } from "react";

import { ApiError } from "../../api/client";
import { ListSkeleton } from "../../components/Skeleton";
import { describeError } from "../../lib/errors";
import { useRegistryFeeds } from "./useImport";
import type { RegistryFeed, Repository } from "./useImport";

/**
 * GTFS データリポジトリからフィードを選ぶ（UI 設計 13-1 / API 設計 5-2）。
 *
 * 画面として守っていることが 3 つある。
 *
 *   1. **期限切れの版を既定で出さない。** 古いダイヤを誤って取り込む事故を防ぐ。
 *      出すときは「期限切れ」と明示する
 *   2. **ライセンスを必ず見せる。** 出所と条件を確認しないまま取り込ませない
 *   3. **URL は扱わない。** 選ぶのは事業者とフィードで、ダウンロード URL は
 *      サーバが取り込み直前に解決する（署名付き URL の期限があるため）
 */
export function RepositoryPicker({
  repository,
  selected,
  onSelect,
}: {
  repository: Repository;
  selected: RegistryFeed | null;
  onSelect: (feed: RegistryFeed | null) => void;
}) {
  const [keyword, setKeyword] = useState("");
  const [prefectureId, setPrefectureId] = useState<number | null>(null);
  const [includeExpired, setIncludeExpired] = useState(false);

  const feeds = useRegistryFeeds(
    repository.name,
    { keyword, prefectureId, includeExpired },
    repository.available,
  );

  if (!repository.available) {
    return (
      <div className="mt-3 rounded border border-[var(--ui-border)] bg-[var(--ui-surface-subtle)] px-3 py-2 text-sm bg-[var(--ui-surface)]">
        <p>{repository.reason ?? "リポジトリに接続できません。"}</p>
        <p className="mt-1 text-xs text-[var(--ui-text-muted)]">
          ZIP のアップロードと URL 取り込みは利用できます。
        </p>
      </div>
    );
  }

  return (
    <div className="mt-3 space-y-2">
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex-1 text-xs">
          事業者名・フィード名で検索
          <input
            type="search"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            placeholder="富山地方鉄道 / toyama"
            className="mt-0.5 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm bg-[var(--ui-surface)]"
          />
        </label>
        <label className="text-xs">
          都道府県
          <select
            value={prefectureId ?? ""}
            onChange={(event) =>
              setPrefectureId(event.target.value ? Number(event.target.value) : null)
            }
            className="mt-0.5 block rounded border border-[var(--ui-border)] px-1 py-1 text-sm bg-[var(--ui-surface)]"
          >
            <option value="">すべて</option>
            {(feeds.data?.prefectures ?? []).map((pref) => (
              <option key={pref.id} value={pref.id}>
                {pref.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1 text-xs">
          <input
            type="checkbox"
            checked={includeExpired}
            onChange={(event) => setIncludeExpired(event.target.checked)}
          />
          期限切れも表示
        </label>
      </div>

      {feeds.isError && (
        <p className="rounded border border-[var(--state-error-border)] bg-[var(--state-error-bg)] px-3 py-2 text-xs text-[var(--state-error-text)]">
          {ApiError.is(feeds.error)
            ? describeError(feeds.error).message
            : "リポジトリを検索できませんでした。"}
        </p>
      )}

      {feeds.data && (
        <>
          <p className="text-xs text-[var(--ui-text-muted)]">
            {feeds.data.total.toLocaleString()} 件
            {feeds.data.has_more ? `（先頭 ${feeds.data.items.length} 件を表示）` : ""}
            {feeds.isFetching ? " 更新中…" : ""}
          </p>

          <ul
            className="max-h-72 divide-y divide-[var(--ui-border)] overflow-y-auto rounded border border-[var(--ui-border)]"
            role="listbox"
            aria-label="リポジトリのフィード"
          >
            {feeds.data.items.map((feed) => {
              const active = selected?.key === feed.key;
              return (
                <li key={feed.key}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={active}
                    onClick={() => onSelect(active ? null : feed)}
                    className={`flex w-full flex-wrap items-baseline gap-x-2 gap-y-0.5 px-3 py-2 text-left text-sm ${
                      active
                        ? "bg-[var(--ui-accent-soft)]"
                        : "hover:bg-[var(--ui-surface-subtle)]"
                    }`}
                  >
                    <span className="font-medium">{feed.organization_name}</span>
                    <span className="text-[var(--ui-text-muted)]">{feed.feed_name}</span>
                    {feed.prefecture && (
                      <span className="rounded bg-[var(--state-neutral-bg)] px-1 text-xs text-[var(--ui-text-muted)] bg-[var(--ui-surface-subtle)]">
                        {feed.prefecture}
                      </span>
                    )}
                    {feed.expired && (
                      <span className="rounded bg-[var(--state-warning-bg)] px-1 text-xs text-[var(--state-warning-text)]">
                        期限切れ
                      </span>
                    )}
                    <span className="ml-auto text-xs tabular-nums text-[var(--ui-text-muted)]">
                      {feed.valid_from ?? "?"} 〜 {feed.valid_to ?? "?"}
                    </span>
                  </button>
                </li>
              );
            })}
            {feeds.data.items.length === 0 && (
              <li className="px-3 py-6 text-center text-sm text-[var(--ui-text-muted)]">
                該当するフィードがありません。
                {!includeExpired && "「期限切れも表示」で見つかる場合があります。"}
              </li>
            )}
          </ul>
        </>
      )}

      {feeds.isPending && !feeds.data && (
        <ListSkeleton rows={4} label="カタログを読み込み中…" />
      )}

      {selected !== null && <SelectedFeed feed={selected} />}
    </div>
  );
}

/** 選んだフィードの詳細。**ライセンスと出所を確認してから取り込ませる。** */
function SelectedFeed({ feed }: { feed: RegistryFeed }) {
  return (
    <dl className="grid gap-x-3 gap-y-1 rounded border border-[var(--state-info-border)] bg-[var(--state-info-bg)] px-3 py-2 text-xs sm:grid-cols-[6rem_1fr]">
      <dt className="text-[var(--ui-accent)]">事業者</dt>
      <dd>
        {feed.organization_name}
        {feed.organization_web_url && (
          <a
            href={feed.organization_web_url}
            target="_blank"
            rel="noreferrer"
            className="ml-1 underline"
          >
            サイト
          </a>
        )}
      </dd>
      <dt className="text-[var(--ui-accent)]">フィード</dt>
      <dd>
        {feed.feed_name}（{feed.key}）
        {feed.page_url && (
          <a href={feed.page_url} target="_blank" rel="noreferrer" className="ml-1 underline">
            リポジトリで見る
          </a>
        )}
      </dd>
      <dt className="text-[var(--ui-accent)]">有効期間</dt>
      <dd className="tabular-nums">
        {feed.valid_from ?? "?"} 〜 {feed.valid_to ?? "?"}
        {feed.expired && (
          <strong className="ml-1 text-[var(--state-warning-text)]">
            この版は有効期間が過ぎています
          </strong>
        )}
      </dd>
      <dt className="text-[var(--ui-accent)]">ライセンス</dt>
      <dd>
        {feed.license_url ? (
          <a href={feed.license_url} target="_blank" rel="noreferrer" className="underline">
            {feed.license_id ?? "ライセンス"}
          </a>
        ) : (
          (feed.license_id ?? "—")
        )}
      </dd>
      <dt className="text-[var(--ui-accent)]">最終更新</dt>
      <dd className="tabular-nums">
        {feed.last_updated_at ? feed.last_updated_at.slice(0, 16).replace("T", " ") : "—"}
      </dd>
    </dl>
  );
}
