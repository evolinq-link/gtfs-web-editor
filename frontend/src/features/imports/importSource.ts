/**
 * 取り込み元の状態と、送信できるかの判定。
 *
 * **取り込み画面とウィザードで同じ判定を使う。** 片方だけ緩いと、一方の画面
 * からは送れて他方からは送れないという食い違いが生まれる。
 *
 * コンポーネントを含めないのは Fast Refresh のため（components 以外を
 * 同居させると無効になる）。
 */

import type { RevisionRole } from "../../api/types";
import type { FeedRid, ImportLimits, RegistryFeed } from "./useImport";

export type ImportSource = "upload" | "url" | "repository";

export interface ImportSourceState {
  source: ImportSource;
  file: File | null;
  url: string;
  feed: RegistryFeed | null;
  /** リポジトリからの取り込みでだけ使う（現行 / 改正前 / 改正後・任意）。 */
  revisionRole: RevisionRole | null;
  /** リポジトリからの取り込みでだけ使う（版指定。既定は現在）。 */
  rid: FeedRid;
}

export const emptyImportSource: ImportSourceState = {
  source: "upload",
  file: null,
  url: "",
  feed: null,
  revisionRole: null,
  rid: "current",
};

/** 送信できる状態か。ウィザードと取り込み画面で同じ判定を使う。 */
export function isSourceReady(
  state: ImportSourceState,
  limits: ImportLimits | undefined,
): boolean {
  if (state.source === "upload") {
    if (state.file === null) return false;
    const max = limits?.max_upload_size ?? 0;
    if (max > 0 && state.file.size > max) return false;
    return (
      state.file.name.toLowerCase().endsWith(".zip") ||
      state.file.type === "application/zip"
    );
  }
  if (state.source === "url") return state.url.trim() !== "";
  return state.feed !== null;
}
