/**
 * サイドバーの組の開閉（UI 設計 1-3 / 17-1）。
 *
 * **作業の途中で毎回開き直させない。** 停留所と便を往復する作業では、開いた
 * 組が閉じてしまうと毎回同じ操作を繰り返すことになる。Dataset ごとに覚える
 * （フィードによって触る組が違う）。
 *
 * サーバへ持たせないのは `tableSettings` と同じ理由で、端末ごとの好みである。
 */

const PREFIX = "gtfs-server.menuGroups";

/**
 * 既定で開く組。**GTFS テーブルだけを畳んでおく。**
 *
 * GTFS テーブルは 7 組・十数テーブルあり、他のメニューと並べて全部開くと
 * サイドバーが長くなりすぎる。それ以外の上段 3 メニュー（確認・作成・
 * 住民向け）は項目数が少なく、畳む利点より「最初に目に入ってほしい」
 * 価値のほうが大きいため既定で開く。
 */
export const DEFAULT_OPEN_GROUPS = ["menu_confirm", "menu_create", "menu_residents"];

function keyOf(datasetId: number): string {
  return `${PREFIX}.${datasetId}`;
}

export function loadOpenGroups(datasetId: number): string[] {
  try {
    const raw = window.localStorage.getItem(keyOf(datasetId));
    if (!raw) return DEFAULT_OPEN_GROUPS;
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return DEFAULT_OPEN_GROUPS;
    return parsed.filter((item): item is string => typeof item === "string");
  } catch {
    return DEFAULT_OPEN_GROUPS;
  }
}

export function saveOpenGroups(datasetId: number, groups: string[]): void {
  try {
    window.localStorage.setItem(keyOf(datasetId), JSON.stringify(groups));
  } catch {
    // 覚えられないだけで、開閉そのものは効く
  }
}
