import { describe, expect, it } from "vitest";

import type { Page, Project } from "../../api/types";
import { soloFreeProject } from "./soloFree";

function page(items: Partial<Project>[]): Page<Project> {
  return { items: items as Project[], total: items.length, page: 1, page_size: 5, has_more: false };
}

describe("soloFreeProject", () => {
  it("一般の利用者で、Free の Project が 1 件だけなら、それを返す", () => {
    const only = { id: 1, plan: "free" } as const;
    expect(soloFreeProject(page([only]), false)).toEqual(only);
  });

  it("プロジェクトを管理できる人（システム管理者）は対象にしない", () => {
    expect(soloFreeProject(page([{ id: 1, plan: "free" }]), true)).toBeNull();
  });

  it("Basic プラン、または 2 件以上なら対象にしない", () => {
    expect(soloFreeProject(page([{ id: 1, plan: "basic" }]), false)).toBeNull();
    expect(soloFreeProject(page([{ id: 1, plan: "free" }, { id: 2, plan: "free" }]), false)).toBeNull();
  });

  it("まだ読み込めていなければ対象にしない", () => {
    expect(soloFreeProject(undefined, false)).toBeNull();
  });
});
