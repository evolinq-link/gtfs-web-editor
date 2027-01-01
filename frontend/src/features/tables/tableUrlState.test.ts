import { describe, expect, it } from "vitest";

import {
  appendCursorParam,
  applyKeywordToParams,
  cursorStackFromParams,
  popCursorParam,
} from "./tableUrlState";

describe("tableUrlState", () => {
  it("カーソル式ページ送りを進めて戻れる（履歴の各 URL が行を決める）", () => {
    const first = new URLSearchParams("q=駅&page=1");
    const second = appendCursorParam(first, 101);
    const third = appendCursorParam(second, 202);

    expect(second.toString()).toBe("q=%E9%A7%85&page=1&after=101");
    expect(third.toString()).toBe("q=%E9%A7%85&page=1&after=101&after=202");
    expect(cursorStackFromParams(third)).toEqual([101, 202]);

    // 戻る: 最後のカーソルだけが落ち、前のページの URL に一致する
    expect(popCursorParam(third).toString()).toBe(second.toString());
    expect(popCursorParam(second).toString()).toBe(first.toString());
  });

  it("検索を確定するとページ 1・カーソルなしへ戻り、他の条件は保つ", () => {
    const current = new URLSearchParams("f=stop_id:eq:S1&page=3&after=10&after=20");
    const next = applyKeywordToParams(current, " 市役所 ");
    expect(next.get("q")).toBe("市役所");
    expect(next.get("page")).toBe("1");
    expect(next.get("f")).toBe("stop_id:eq:S1");
    expect(next.getAll("after")).toEqual([]);
  });

  it("検索を空にすると q を消す（検索解除）", () => {
    const current = new URLSearchParams("q=駅&page=2&after=5");
    const next = applyKeywordToParams(current, "   ");
    expect(next.has("q")).toBe(false);
    expect(next.get("page")).toBe("1");
    expect(next.has("after")).toBe(false);
  });

  it("戻る・進むは同じ URL から同じカーソル履歴を復元する", () => {
    const history = [
      new URLSearchParams(""),
      applyKeywordToParams(new URLSearchParams(""), "駅"),
      appendCursorParam(applyKeywordToParams(new URLSearchParams(""), "駅"), 123),
    ];
    // 進む
    expect(history.map((item) => item.toString())).toEqual([
      "",
      "q=%E9%A7%85&page=1",
      "q=%E9%A7%85&page=1&after=123",
    ]);
    // 戻る（URL だけから状態を復元できる）
    expect(applyKeywordToParams(history[1] ?? new URLSearchParams(), "")).toBeDefined();
    expect(cursorStackFromParams(history[2] ?? new URLSearchParams())).toEqual([123]);
  });
});
