import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useParams,
} from "react-router-dom";

import type { TableSpec } from "../../api/types";
import { useI18n } from "../../i18n/context";
import type { MessageKey } from "../../i18n/context";
import { Breadcrumbs } from "../../components/Breadcrumbs";
import { loadOpenGroups, saveOpenGroups } from "../../lib/menuGroups";
import { useTableSpecs } from "../tables/useTableData";
import { useDatasetSummary } from "./useDatasets";

/**
 * Dataset 配下の共通枠（UI 設計 4章のサイドバー）。
 *
 * **テーブル一覧はサイドバーに出す。** 19 テーブルを行き来する作業が中心に
 * なるため、毎回 Dataset Detail へ戻る導線では手数が増える。
 *
 * 表示するテーブルは **spec と行数キャッシュの積**で決める。0 行のテーブルも
 * 出すが、行数を添えて薄く見せる（存在しないのか空なのかを区別できる）。
 *
 * **23 テーブルを平らに並べない**（UI 設計 1-3）。役割で束ねて畳めるようにする。
 * 組の分け方はサーバの `group` に従う — 画面にテーブル名の一覧を持つと、
 * テーブルが増えたときに直し忘れる。
 *
 * 2 つの配慮を入れている。
 *   - **いま見ているテーブルの組は必ず開く**（畳んだ中に現在位置が隠れない）
 *   - 開閉は Dataset ごとに覚える（作業の途中で毎回開き直させない）
 */

/** 組の並び順。GTFS を作る順（事業者 → 停留所 → 路線 → 便）に合わせる。 */
const GROUP_ORDER = [
  "agency",
  "stops",
  "routes",
  "schedule",
  "fares",
  "translations",
  "legacy_jp",
  "other",
] as const;

/** GTFS テーブル全体を束ねる折りたたみの開閉キー。既定は畳む。 */
const TABLES_SECTION_KEY = "gtfs_tables";

/** 上段 3 メニューの開閉キーと、それぞれが担う画面（`useLocation` との突合用）。 */
const CONFIRM_SECTION_KEY = "menu_confirm";
const CREATE_SECTION_KEY = "menu_create";
const RESIDENTS_SECTION_KEY = "menu_residents";

const CONFIRM_PATHS = ["", "map", "validation", "diff"];
const CREATE_PATHS = [
  "create",
  "import",
  "tables/trips",
  "fares",
  "readings",
  "export",
];
const RESIDENTS_PATHS = ["stop-timetable", "my-timetable"];

/** 今の URL がこの組の画面かどうか。**畳んでいても、そこにいる間は開く。** */
function isCurrentSection(
  pathname: string,
  datasetId: number,
  paths: string[],
): boolean {
  const base = `/datasets/${datasetId}`;
  return paths.some((segment) => {
    const full = segment ? `${base}/${segment}` : base;
    return segment === ""
      ? pathname === full
      : pathname === full || pathname.startsWith(`${full}/`);
  });
}

const SCREEN_LABELS: Record<string, string> = {
  map: "地図",
  validation: "品質チェック",
  diff: "改正差分",
  create: "GTFS作成",
  import: "取り込み",
  export: "出力",
  "feed-info": "基本情報",
  readings: "読み仮名・翻訳",
  fares: "運賃",
  "stop-timetable": "バス停時刻表",
  "my-timetable": "マイ時刻表",
};

export function DatasetLayout({
  datasetIdOverride,
  children,
}: {
  datasetIdOverride?: number;
  children?: ReactNode;
} = {}) {
  const params = useParams<{ ds?: string }>();
  const datasetId = datasetIdOverride ?? Number(params.ds);

  const summary = useDatasetSummary(datasetId);
  const specs = useTableSpecs(
    summary.data?.dataset.validation_profile ?? undefined,
  );

  const { t } = useI18n();
  const location = useLocation();
  // `?? {}` を直に書くと毎レンダーで別物になり、下の useMemo が効かない
  const rowCounts = useMemo(
    () => summary.data?.row_counts ?? {},
    [summary.data],
  );

  /** 組ごとのテーブル（行数の多い順）。 */
  const grouped = useMemo(() => {
    const buckets = new Map<string, TableSpec[]>();
    for (const table of specs.data?.tables ?? []) {
      // **メニューに置かない表**（`shape_points`）。画面は残るが、入口は
      // shapes の行から。ここへ並べても shapes へ案内するだけの項目になる
      if (table.menu_hidden) continue;
      const key = GROUP_ORDER.includes(
        table.group as (typeof GROUP_ORDER)[number],
      )
        ? table.group
        : "other";
      const bucket = buckets.get(key);
      if (bucket) bucket.push(table);
      else buckets.set(key, [table]);
    }
    for (const bucket of buckets.values()) {
      bucket.sort(
        (a, b) => (rowCounts[b.table] ?? 0) - (rowCounts[a.table] ?? 0),
      );
    }
    return GROUP_ORDER.map((key) => ({
      key,
      tables: buckets.get(key) ?? [],
    })).filter((item) => item.tables.length > 0);
  }, [specs.data, rowCounts]);

  /** いま開いている表・専用画面（URL から読む）。その組は必ず開く。 */
  const pathname = location.pathname;
  const currentTable =
    pathname.match(/\/tables\/([^/]+)/)?.[1] ??
    (/\/trips\/[^/]+/.test(pathname)
      ? "trips"
      : /\/services\/[^/]+/.test(pathname)
        ? "services"
        : /\/shapes\/[^/]+/.test(pathname)
          ? "shapes"
          : pathname.endsWith("/feed-info")
            ? "feed_info"
            : null);
  const currentGroup =
    specs.data?.tables.find((item) => item.table === currentTable)?.group ??
    null;
  const isAuditScoped = pathname.endsWith("/audit-log");
  const currentTableSpec = specs.data?.tables.find((item) => item.table === currentTable);
  const screenLabel = (() => {
    if (currentTable) {
      if (/\/trips\/[^/]+/.test(pathname)) return "便詳細";
      if (/\/services\/[^/]+/.test(pathname)) return "運行日";
      if (/\/shapes\/[^/]+/.test(pathname)) return "形状編集";
      return currentTableSpec?.label ?? currentTable;
    }
    if (isAuditScoped) return "変更履歴（監査ログ）";
    const segment = pathname.replace(new RegExp(`^/datasets/${datasetId}/?`), "");
    if (segment === "") return "概要";
    if (segment.startsWith("fares/zones")) return "運賃ゾーン";
    if (segment.startsWith("fares/distance")) return "運賃距離";
    return SCREEN_LABELS[segment] ?? segment;
  })();
  const datasetSummary = summary.data?.dataset;
  const breadcrumbItems = [
    datasetSummary?.project
      ? { label: datasetSummary.project.name, to: `/projects/${datasetSummary.project.id}` }
      : { label: "プロジェクト", to: "/dashboard" },
    {
      label: datasetSummary?.name ?? `Dataset #${datasetId}`,
      to: `/datasets/${datasetId}`,
    },
    { label: screenLabel },
  ];

  const [openGroups, setOpenGroups] = useState<string[]>(() =>
    loadOpenGroups(datasetId),
  );
  useEffect(() => {
    setOpenGroups(loadOpenGroups(datasetId));
  }, [datasetId]);

  const toggleGroup = (key: string, open: boolean) => {
    const next = open
      ? [...new Set([...openGroups, key])]
      : openGroups.filter((item) => item !== key);
    setOpenGroups(next);
    saveOpenGroups(datasetId, next);
  };

  // **今どこかの表を見ている間は、束ねた折りたたみごと必ず開く。**
  const tablesOpen =
    openGroups.includes(TABLES_SECTION_KEY) || currentGroup !== null;

  // **上段 3 メニューは既定で開く**（`DEFAULT_OPEN_GROUPS`）。手動で畳んで
  // いても、今その組の画面を見ている間は開く（GTFS テーブルの組と同じ規則）。
  const confirmOpen =
    openGroups.includes(CONFIRM_SECTION_KEY) ||
    isCurrentSection(location.pathname, datasetId, CONFIRM_PATHS) ||
    isAuditScoped;
  const createOpen =
    openGroups.includes(CREATE_SECTION_KEY) ||
    isCurrentSection(location.pathname, datasetId, CREATE_PATHS);
  const residentsOpen =
    openGroups.includes(RESIDENTS_SECTION_KEY) ||
    isCurrentSection(location.pathname, datasetId, RESIDENTS_PATHS);

  const linkClass = ({ isActive, isPending }: { isActive: boolean; isPending: boolean }) =>
    `flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm ${
      isActive
        ? "bg-[var(--ui-accent-soft)] font-semibold text-[var(--ui-accent)]"
        : isPending
          ? "text-[var(--ui-text-muted)] underline underline-offset-4 dark:text-[var(--ui-disabled-text)]"
          : "text-[var(--ui-text)] hover:underline"
    }`;

  return (
    <div className="dataset-layout grid gap-6 md:grid-cols-[14rem_1fr]">
      <aside className="dataset-sidebar">
        <div className="dataset-sidebar-body space-y-4">
        <div>
          <Link
            to={`/datasets/${datasetId}`}
            className="text-sm font-semibold hover:underline"
            title={summary.data?.dataset.name}
          >
            {summary.data?.dataset.name ?? `Dataset #${datasetId}`}
          </Link>
          <p className="text-xs text-[var(--ui-text-muted)]">
            {summary.data?.dataset.project?.name ?? ""}
          </p>
        </div>

        {/* **メニューを役割で4つに分ける。** 「確認」「作成」「住民サービス」
            「GTFSテーブル」は目的が違う作業であり、フラットに並べると
            どれが今やりたい作業の入口か探しにくい。「確認」を最上段に
            置くのは、まずこの Dataset が今どういう状態かを見てから
            作業に入る流れに合わせるため。**既定で畳むのは GTFS テーブル
            だけ**（`lib/menuGroups.ts::DEFAULT_OPEN_GROUPS`）。 */}
        <details
          open={confirmOpen}
          onToggle={(event) =>
            toggleGroup(CONFIRM_SECTION_KEY, event.currentTarget.open)
          }
        >
          <summary className="cursor-pointer px-2 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)] hover:text-[var(--ui-text-muted)]">
            {t("nav.groupConfirm")}
          </summary>
          <nav className="mt-1 space-y-0.5" aria-label={t("nav.groupConfirm")}>
            <NavLink to={`/datasets/${datasetId}`} end className={linkClass}>
              {t("nav.overview")}
            </NavLink>
            <NavLink to={`/datasets/${datasetId}/map`} className={linkClass}>
              {t("nav.map")}
            </NavLink>
            <NavLink
              to={`/datasets/${datasetId}/validation`}
              className={linkClass}
            >
              {t("nav.validation")}
              {summary.data && summary.data.validation.error_count > 0 && (
                <span className="ml-auto rounded bg-[var(--state-error-bg)] px-1 text-xs text-[var(--state-error-text)]">
                  {summary.data.validation.error_count}
                </span>
              )}
            </NavLink>
            <NavLink to={`/datasets/${datasetId}/diff`} className={linkClass}>
              {t("nav.datasetDiff")}
            </NavLink>
            {/* 削除・変更の履歴へ迷わず辿れるようにする。監査ログは Project の
                オーナー等 view_audit 権限を持つ人だけが見られる */}
            {summary.data?.dataset.project && summary.data.dataset.permissions.view_audit && (
              <NavLink
                to={`/projects/${summary.data.dataset.project.id}/audit-log?dataset=${datasetId}`}
                className={linkClass}
              >
                変更履歴（監査ログ）
              </NavLink>
            )}
          </nav>
        </details>

        <details
          open={createOpen}
          onToggle={(event) =>
            toggleGroup(CREATE_SECTION_KEY, event.currentTarget.open)
          }
        >
          <summary className="cursor-pointer px-2 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)] hover:text-[var(--ui-text-muted)]">
            {t("nav.groupCreate")}
          </summary>
          <nav className="mt-1 space-y-0.5" aria-label={t("nav.groupCreate")}>
            {/* **作る順のおすすめをまとめた入口。** 取り込みは独立した画面なので、
                サイドバーに入口を置いて現在位置が分かるようにする。便の編集・
                運賃・読み仮名は概要画面や GTFS作成 から進める。 */}
            <NavLink to={`/datasets/${datasetId}/create`} className={linkClass}>
              {t("nav.creationChecklist")}
            </NavLink>
            <NavLink to={`/datasets/${datasetId}/import`} className={linkClass}>
              {t("nav.import")}
            </NavLink>
            <NavLink to={`/datasets/${datasetId}/export`} className={linkClass}>
              {t("nav.export")}
            </NavLink>
          </nav>
        </details>

        <details
          open={residentsOpen}
          onToggle={(event) =>
            toggleGroup(RESIDENTS_SECTION_KEY, event.currentTarget.open)
          }
        >
          <summary className="cursor-pointer px-2 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)] hover:text-[var(--ui-text-muted)]">
            {t("nav.groupResidents")}
          </summary>
          <nav
            className="mt-1 space-y-0.5"
            aria-label={t("nav.groupResidents")}
          >
            <NavLink
              to={`/datasets/${datasetId}/stop-timetable`}
              className={linkClass}
            >
              {t("nav.stopTimetable")}
            </NavLink>
            <NavLink
              to={`/datasets/${datasetId}/my-timetable`}
              className={linkClass}
            >
              {t("nav.myTimetable")}
            </NavLink>
          </nav>
        </details>

        {/* GTFS テーブルは 7 組・十数テーブルあり、他の 3 メニューと違って
            既定で畳んでおく（`DEFAULT_OPEN_GROUPS` 参照）。**いま見ている
            表の組がある間は必ず開く**（畳んだ中に現在位置が隠れないように）。 */}
        <details
          open={tablesOpen}
          onToggle={(event) =>
            toggleGroup(TABLES_SECTION_KEY, event.currentTarget.open)
          }
        >
          <summary className="cursor-pointer px-2 text-xs font-semibold tracking-wide text-[var(--ui-text-muted)] hover:text-[var(--ui-text-muted)]">
            {t("nav.tables")}
          </summary>
          <nav className="mt-1 space-y-1" aria-label={t("nav.tableList")}>
            {grouped.map((group) => {
              // **現在位置の組は必ず開く。** 畳んだ中に「いま見ている表」が
              // 隠れると、どこにいるのか分からなくなる
              const open =
                openGroups.includes(group.key) || currentGroup === group.key;
              const rows = group.tables.reduce(
                (total, table) => total + (rowCounts[table.table] ?? 0),
                0,
              );
              return (
                <details
                  key={group.key}
                  open={open}
                  onToggle={(event) =>
                    toggleGroup(group.key, event.currentTarget.open)
                  }
                  className="rounded"
                >
                  <summary className="flex cursor-pointer items-center gap-1 rounded px-2 py-1 text-xs font-medium text-[var(--ui-text-muted)] hover:bg-[var(--ui-surface-subtle)]">
                    {t(`groups.${group.key}` as MessageKey)}
                    <span className="ml-auto text-[10px] tabular-nums text-[var(--ui-disabled-text)]">
                      {rows > 0 ? rows.toLocaleString() : ""}
                    </span>
                  </summary>
                  <div className="mt-0.5 space-y-0.5 pl-2">
                    {group.tables.map((table) => {
                      const count = rowCounts[table.table] ?? 0;
                      return (
                        <NavLink
                          key={table.table}
                          // **1 行しかない表は設定画面へ送る。** 表で見せると
                          // 「+ 新規」で 2 行目を作れてしまう
                          to={
                            table.single_row
                              ? `/datasets/${datasetId}/${table.resource}`
                              : `/datasets/${datasetId}/tables/${table.table}`
                          }
                          end
                          className={({ isActive, isPending }) =>
                            linkClass({
                              isActive: isActive || currentTable === table.table,
                              isPending,
                            })
                          }
                          title={`${table.label}（${table.gtfs_file ?? table.table} / Tier ${table.tier}）`}
                        >
                          <span
                            className={
                              count === 0
                                ? "text-[var(--ui-disabled-text)] dark:text-[var(--ui-disabled-text)]"
                                : ""
                            }
                          >
                            {table.table}
                          </span>
                          <span className="ml-auto text-xs tabular-nums text-[var(--ui-text-muted)]">
                            {count > 0 ? count.toLocaleString() : ""}
                          </span>
                        </NavLink>
                      );
                    })}
                  </div>
                </details>
              );
            })}
          </nav>
        </details>
        </div>
        <div className="dataset-sidebar-footer border-t border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-1.5 bg-[var(--ui-surface)]">
          <p className="text-[10px] text-[var(--ui-text-muted)]">メニュー内をスクロール可</p>
          <Link to="/manual" className="text-sm font-medium text-[var(--ui-accent)] underline">使い方ガイド</Link>
        </div>
      </aside>

      <div className="dataset-content min-w-0">
        <div className="mb-3">
          <Breadcrumbs items={breadcrumbItems} />
        </div>
        {children ?? <Outlet />}
      </div>
    </div>
  );
}
