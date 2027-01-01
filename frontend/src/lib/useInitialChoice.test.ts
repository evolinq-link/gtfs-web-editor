import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useInitialChoice } from "./useInitialChoice";

describe("useInitialChoice", () => {
  it("設定値が後から届いても、それを初期値にする", () => {
    const { result, rerender } = renderHook(
      ({ server }: { server: string | undefined }) => useInitialChoice(server, "gtfs_jp_4"),
      { initialProps: { server: undefined as string | undefined } },
    );
    expect(result.current[0]).toBe("gtfs_jp_4");

    rerender({ server: "as_imported" });
    expect(result.current[0]).toBe("as_imported");
  });

  it("利用者が選んだ後は、設定値で上書きしない", () => {
    const { result, rerender } = renderHook(
      ({ server }: { server: string | undefined }) => useInitialChoice(server, "gtfs_jp_4"),
      { initialProps: { server: undefined as string | undefined } },
    );
    act(() => result.current[1]("gtfs_jp_3"));
    rerender({ server: "as_imported" });
    expect(result.current[0]).toBe("gtfs_jp_3");
  });
});
