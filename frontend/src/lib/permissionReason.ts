import type { Permission } from "../api/types";

/**
 * 権限が無いときの理由（UI 設計 1-5 / 1-6）。
 *
 * **操作の入口は消さずに無効化し、理由を添える。**
 *
 * ボタンごと消すと「この製品にその機能は無い」と受け取られ、権限を依頼する
 * という発想にたどり着かない。無効＋理由なら「自分の権限では押せない」と
 * 伝わる。逆に、ナビゲーションの管理者専用項目（ユーザー管理など）は
 * 非表示のままにする。権限の無い人に並べても選ぶ意味がなく、行き先が増えるだけ。
 *
 * 文言をここに集約するのは、画面ごとに言い方が違うと「権限の問題なのか
 * 状態の問題なのか」が読み取れなくなるためである。
 */

/**
 * **Project 内の権限は Project の役割で言う。** 一般の利用者の権限は所属先の
 * 役割（オーナー / 編集者 / 閲覧者）で決まり、ユーザーごとの権限（管理者など）は
 * システム管理者のときにしか効かない。「editor 以上」と言われても、利用者は
 * 誰に何を頼めばよいか分からない。
 */
const ROLE_OF: Record<Permission, string> = {
  manage_users: "システムの管理者",
  manage_projects: "システムの管理者",
  manage_datasets: "Project のオーナー",
  edit_gtfs: "Project の編集者以上",
  import: "Project の編集者以上",
  export: "Project の編集者以上",
  apply_diff: "Project の編集者以上",
  use_routing: "Project の編集者以上",
  manage_realtime: "Project の編集者以上",
  view_audit: "Project のオーナー",
  manage_settings: "システムの管理者",
};

const WHAT_OF: Partial<Record<Permission, string>> = {
  manage_projects: "プロジェクトの作成・削除",
  manage_datasets: "Dataset の作成・削除",
  edit_gtfs: "GTFS の編集",
  import: "GTFS の取り込み",
  export: "GTFS の出力",
  use_routing: "経路探索の実行",
  view_audit: "監査ログの閲覧",
};

/**
 * 無効にした操作の理由。`null` を返したら操作できる。
 *
 * `readonly`（Dataset の読み取り専用）を権限より先に見る。権限があっても
 * 押せない状態のほうが、利用者にとって直接の原因である。
 */
export function disabledReason(
  permission: Permission,
  granted: boolean,
  options: { readonly?: boolean; busy?: boolean } = {},
): string | null {
  if (options.busy) return "取り込み処理中は変更できません。完了を待ってください。";
  if (options.readonly) {
    return "この Dataset は読み取り専用です。概要画面の設定を変えると編集できます。";
  }
  if (!granted) {
    const what = WHAT_OF[permission] ?? "この操作";
    return `${what}には${ROLE_OF[permission]}の権限が必要です。Project のオーナーか管理者に依頼してください。`;
  }
  return null;
}
