import { Link } from "react-router-dom";

import { Icon } from "./Icon";

export interface BreadcrumbItem {
  label: string;
  to?: string;
}

/**
 * 現在地のパンくず。プロジェクト／データセット／画面の階層を常に示す。
 *
 * 最後の要素は現在の画面なのでリンクにしない。
 */
export function Breadcrumbs({ items }: { items: BreadcrumbItem[] }) {
  if (items.length === 0) return null;
  return (
    <nav aria-label="パンくず" className="breadcrumbs">
      {items.map((item, index) => {
        const last = index === items.length - 1;
        return (
          <span key={`${item.label}-${index}`} className="inline-flex items-center gap-1">
            {index > 0 && <Icon name="chevronRight" size={12} className="crumbs-sep" />}
            {item.to && !last ? (
              <Link to={item.to} className="hover:underline">
                {item.label}
              </Link>
            ) : (
              <span aria-current={last ? "page" : undefined} className={last ? "font-medium text-[var(--ui-text)]" : ""}>
                {item.label}
              </span>
            )}
          </span>
        );
      })}
    </nav>
  );
}
