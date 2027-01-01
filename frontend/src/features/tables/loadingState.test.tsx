import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Pagination } from "./TableControls";

describe("Pagination loading state", () => {
  it("初回取得中に 0 件と表示しない", () => {
    render(
      <Pagination
        page={1}
        pageSize={50}
        total={null}
        hasMore={false}
        rowCount={0}
        loading
        keyset={false}
        onPageChange={() => {}}
        onNext={() => {}}
        onPrevious={() => {}}
        canGoBack={false}
      />,
    );

    expect(screen.getByRole("status").textContent).toContain("件数を読み込み中");
    expect(screen.queryByText("0 件")).toBeNull();
  });

  it("取得完了後は件数を表示する", () => {
    render(
      <Pagination
        page={1}
        pageSize={50}
        total={0}
        hasMore={false}
        rowCount={0}
        keyset={false}
        onPageChange={() => {}}
        onNext={() => {}}
        onPrevious={() => {}}
        canGoBack={false}
      />,
    );

    expect(screen.getByText("0 件")).toBeTruthy();
  });
});
