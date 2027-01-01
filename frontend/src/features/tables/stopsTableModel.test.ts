import { describe, expect, it } from "vitest";

import {
  STOPS_TABLE_COLUMNS,
  activeStopsRows,
  buildStopsRequestRows,
  existingStopsRow,
  parseClipboardTable,
  pasteIntoStopsRows,
  previewValueText,
} from "./stopsTableModel";
import type { StopsTableRow } from "./stopsTableModel";

describe("stopsTableEntry", () => {
  it("空でない行だけを送り、前後の空白を落とす", () => {
    const rows: StopsTableRow[] = [
      { key: 1, values: {} },
      { key: 2, values: { stop_name: "  駅前  ", stop_lat: "  " } },
      { key: 3, values: { stop_name: "市役所前", stop_id: "3" } },
    ];

    expect(activeStopsRows(rows).map((row) => row.key)).toEqual([2, 3]);
    expect(buildStopsRequestRows(rows)).toEqual([
      { stop_name: "駅前" },
      { stop_name: "市役所前", stop_id: "3" },
    ]);
  });

  it("Excel からのタブ区切り・改行区切りを表にする", () => {
    expect(parseClipboardTable("駅前\t1\t01\r\n市役所前\t2\t02\r\n")).toEqual([
      ["駅前", "1", "01"],
      ["市役所前", "2", "02"],
    ]);
    expect(parseClipboardTable("")).toEqual([]);
    expect(parseClipboardTable('"駅前\r\n東口"\t"A""B"\r\n')).toEqual([
      ["駅前\n東口", 'A"B'],
    ]);
  });

  it("既存行は変更列と版を送り、空欄は消去として扱う", () => {
    const row = existingStopsRow(1, {
      pk: 12, version: 3, stop_id: "0007", stop_name: "駅前", stop_code: "09",
    });
    expect(buildStopsRequestRows([row])).toEqual([]);
    const { rows } = pasteIntoStopsRows([row], 0, 0, [["北口", "0007", ""]], () => 2);
    expect(buildStopsRequestRows(rows)).toEqual([
      { _pk: 12, _version: 3, stop_id: "0007", stop_name: "北口", stop_code: null },
    ]);
  });

  it("貼り付けで足りない行を増やし、列をまたいで設定する", () => {
    let next = 10;
    const nextKey = () => next++;
    const rows: StopsTableRow[] = [{ key: 1, values: {} }];
    const result = pasteIntoStopsRows(
      rows,
      0,
      0,
      [
        ["駅前", "", "01"],
        ["市役所前", "2", "02"],
      ],
      nextKey,
    );

    const [first, second] = result.rows;
    expect(result.rows).toHaveLength(2);
    expect(first?.values).toEqual({
      stop_name: "駅前",
      stop_id: "",
      stop_code: "01",
    });
    expect(second?.values).toEqual({
      stop_name: "市役所前",
      stop_id: "2",
      stop_code: "02",
    });
    expect(second?.key).toBe(10);
  });

  it("参照列の展開値を表示用の文字列にする", () => {
    expect(previewValueText(35.681236)).toBe("35.681236");
    expect(previewValueText({ pk: 4, stop_id: "PARENT1" })).toBe("PARENT1");
    expect(previewValueText(null)).toBe("");
  });

  it("stop_access は末尾の選択式列で、設定と消去を送れる", () => {
    const last = STOPS_TABLE_COLUMNS.at(-1);
    expect(last?.name).toBe("stop_access");
    expect(last?.options?.map((option) => option.value)).toEqual([0, 1]);
    expect(last?.autoSuggestion).not.toBe(true);

    expect(
      buildStopsRequestRows([
        {
          key: 1,
          values: { stop_name: "新規停留所", stop_access: "1" },
        },
      ]),
    ).toEqual([{ stop_name: "新規停留所", stop_access: "1" }]);

    const row = existingStopsRow(1, {
      pk: 12,
      version: 3,
      stop_id: "0007",
      stop_name: "駅前",
      stop_access: 1,
    });
    expect(
      buildStopsRequestRows([
        { ...row, values: { ...row.values, stop_access: "" } },
      ]),
    ).toEqual([
      {
        _pk: 12,
        _version: 3,
        stop_id: "0007",
        stop_access: null,
      },
    ]);
  });

  it("stop_access を足しても従来の列位置の貼り付けは変わらない", () => {
    const result = pasteIntoStopsRows(
      [{ key: 1, values: {} }],
      0,
      0,
      [["駅前", "1", "01"]],
      () => 2,
    );
    expect(result.rows[0]?.values).toMatchObject({
      stop_name: "駅前",
      stop_id: "1",
      stop_code: "01",
    });
    expect(result.rows[0]?.values.stop_access).toBeUndefined();
  });
});
