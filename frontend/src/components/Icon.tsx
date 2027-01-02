import type { ReactNode } from "react";

export type IconName =
  | "chevronDown"
  | "chevronLeft"
  | "chevronRight"
  | "plus"
  | "search"
  | "close"
  | "edit"
  | "copy"
  | "map"
  | "trash"
  | "more"
  | "download"
  | "upload"
  | "check"
  | "alertTriangle"
  | "alertCircle"
  | "info"
  | "calendar"
  | "filter"
  | "columns"
  | "history"
  | "train"
  | "clock"
  | "external";

const PATHS: Record<IconName, ReactNode> = {
  chevronDown: <path d="m4 6 4 4 4-4" />,
  chevronLeft: <path d="m10 4-4 4 4 4" />,
  chevronRight: <path d="m6 4 4 4-4 4" />,
  plus: <path d="M8 3v10M3 8h10" />,
  search: (
    <>
      <circle cx="7" cy="7" r="4" />
      <path d="m10 10 3.5 3.5" />
    </>
  ),
  close: <path d="m4 4 8 8m0-8-8 8" />,
  edit: (
    <>
      <path d="M10.5 3.5 12.5 5.5 6 12H4v-2l6.5-6.5Z" />
      <path d="M3 14h10" />
    </>
  ),
  copy: (
    <>
      <rect x="5" y="5" width="8" height="8" rx="1" />
      <path d="M3 10V4a1 1 0 0 1 1-1h6" />
    </>
  ),
  map: (
    <>
      <path d="m2.5 4 3.5-1.5L10 4l3.5-1.5v9.5L10 13.5 6 12l-3.5 1.5V4Z" />
      <path d="M6 2.5V12m4-8v9.5" />
    </>
  ),
  trash: (
    <>
      <path d="M3.5 5h9M6 5V3.5h4V5m-5.5 0 .5 8h6l.5-8M6.5 7.5v3m3-3v3" />
    </>
  ),
  more: (
    <>
      <circle cx="3.5" cy="8" r=".6" fill="currentColor" />
      <circle cx="8" cy="8" r=".6" fill="currentColor" />
      <circle cx="12.5" cy="8" r=".6" fill="currentColor" />
    </>
  ),
  download: <path d="M8 2.5v7.5m0 0 3-3m-3 3-3-3M3 12.5h10" />,
  upload: <path d="M8 11V3.5m0 0 3 3m-3-3-3 3M3 12.5h10" />,
  check: <path d="m3 8.5 3 3 7-7" />,
  alertTriangle: (
    <>
      <path d="M8 2.5 14 13H2L8 2.5Z" />
      <path d="M8 6.5v3.5m0 1.5v.1" />
    </>
  ),
  alertCircle: (
    <>
      <circle cx="8" cy="8" r="5.5" />
      <path d="M8 5v3.5m0 1.5v.1" />
    </>
  ),
  info: (
    <>
      <circle cx="8" cy="8" r="5.5" />
      <path d="M8 7v4m0-6v.1" />
    </>
  ),
  calendar: (
    <>
      <rect x="2.5" y="3.5" width="11" height="10" rx="1.5" />
      <path d="M5 2v3m6-3v3M2.5 6.5h11" />
    </>
  ),
  filter: <path d="M2.5 3.5h11L9.5 8v4l-3 1V8L2.5 3.5Z" />,
  columns: (
    <>
      <rect x="2.5" y="3" width="11" height="10" rx="1" />
      <path d="M6 3v10m4-10v10" />
    </>
  ),
  history: (
    <>
      <path d="M3 8a5 5 0 1 0 1.5-3.5M3 3v3h3" />
      <path d="M8 5.5V8l2 1.5" />
    </>
  ),
  train: (
    <>
      <rect x="3.5" y="2" width="9" height="10" rx="2.5" />
      <path d="M3.5 8h9M6 12l-1.5 2m5.5-2 1.5 2M6.5 4.5h3" />
      <path d="M6 10h.01m4 0h.01" strokeWidth="2.2" />
    </>
  ),
  clock: (
    <>
      <circle cx="8" cy="8" r="5.5" />
      <path d="M8 4.5V8l2.5 1.5" />
    </>
  ),
  external: <path d="M9.5 2.5h4v4m0-4-6 6m4 1v3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3" />,
};

export function Icon({
  name,
  size = 16,
  className = "",
  strokeWidth = 1.5,
}: {
  name: IconName;
  size?: number;
  className?: string;
  strokeWidth?: number;
}) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`shrink-0 ${className}`}
    >
      {PATHS[name]}
    </svg>
  );
}
