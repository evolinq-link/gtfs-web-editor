import { describe, expect, it } from "vitest";

import { describeDatasetShapes, describeRouteShapes } from "./shapeVisibility";

describe("describeDatasetShapes", () => {
  it("全件表示なら非表示理由を付けない", () => {
    expect(
      describeDatasetShapes({
        total: 3,
        withoutGeometry: 0,
        inView: 3,
        displayed: 3,
        truncated: false,
        layerVisible: true,
        loading: false,
      }),
    ).toBe("形状: 全 3 本中 3 本を表示");
  });

  it("表示範囲外・座標なし・上限打ち切りを理由として明示する", () => {
    const text = describeDatasetShapes({
      total: 10,
      withoutGeometry: 2,
      inView: 5,
      displayed: 3,
      truncated: true,
      layerVisible: true,
      loading: false,
    });

    expect(text).toBe(
      "形状: 全 10 本中 3 本を表示（非表示: 表示範囲外 3 本 / 座標なし 2 本 / 上限のため 2 本省略）",
    );
  });

  it("レイヤ非表示のときは総数だけを示す", () => {
    expect(
      describeDatasetShapes({
        total: 7,
        withoutGeometry: 0,
        inView: null,
        displayed: 0,
        truncated: false,
        layerVisible: false,
        loading: false,
      }),
    ).toBe("形状: 非表示（全 7 本）");
  });

  it("取得中は 0 本と言わない", () => {
    expect(
      describeDatasetShapes({
        total: null,
        withoutGeometry: null,
        inView: null,
        displayed: 0,
        truncated: false,
        layerVisible: true,
        loading: true,
      }),
    ).toBe("形状: 読み込み中…");
  });
});

describe("describeRouteShapes", () => {
  it("上限打ち切りの本数を示す", () => {
    expect(
      describeRouteShapes({ total: 60, displayed: 50, truncated: true, loading: false }),
    ).toBe("形状: 路線の全 60 本中 50 本を表示（上限のため 10 本省略）");
  });

  it("全部表示なら理由を付けない", () => {
    expect(
      describeRouteShapes({ total: 2, displayed: 2, truncated: false, loading: false }),
    ).toBe("形状: 路線の全 2 本中 2 本を表示");
  });
});
