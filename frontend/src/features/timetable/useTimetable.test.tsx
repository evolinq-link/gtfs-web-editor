import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { useStopTimetable } from "./useTimetable";

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("useStopTimetable", () => {
  it("停留所未選択の無効化クエリは isPending だが isLoading ではない", () => {
    // 画面が isPending でスケルトンを出すと、停留所を選ぶ前から
    // 読み込み中表示が残り続けるため、isLoading で判定する
    const { result } = renderHook(() => useStopTimetable(1, null), { wrapper });

    expect(result.current.isPending).toBe(true);
    expect(result.current.isFetching).toBe(false);
    expect(result.current.isLoading).toBe(false);
  });
});
