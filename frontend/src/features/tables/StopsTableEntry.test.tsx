import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../../api/client";
import { StopsTableEntry } from "./StopsTableEntry";

vi.mock("../../api/client", async (importOriginal) => ({
  ...await importOriginal<Record<string, unknown>>(),
  api: { post: vi.fn() },
}));
vi.mock("../../components/toastContext", () => ({
  useToast: () => ({ showSuccess: vi.fn(), showError: vi.fn() }),
}));

vi.mock("./LocationPickerDialog", () => ({
  default: (props: {
    current: unknown; initialCenter: unknown; label: string; excludePk: number | null;
    onPick: (value: { lat: number; lon: number }) => void; onCancel: () => void;
  }) => (
    <div role="dialog">
      <output>{JSON.stringify([props.current, props.initialCenter, props.label, props.excludePk])}</output>
      <button type="button" onClick={() => props.onPick({ lat: 35.5, lon: 139.25 })}>決定</button>
      <button type="button" onClick={props.onCancel}>中止</button>
    </div>
  ),
}));

function renderEntry(props: Partial<Parameters<typeof StopsTableEntry>[0]> = {}) {
  const applied = vi.fn();
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <StopsTableEntry
          datasetId={23}
          editable
          disabledReason={null}
          visibleStops={[
            { pk: 10, version: 2, stop_id: "S1", stop_name: "駅前" },
            { pk: 20, version: 5, stop_id: "S2", stop_name: "市役所" },
          ]}
          selected={new Set()}
          onToggleSelect={vi.fn()}
          onToggleAll={vi.fn()}
          onRequestDelete={vi.fn()}
          onDraftChange={vi.fn()}
          onApplyingChange={vi.fn()}
          onApplied={applied}
          {...props}
        />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return { applied };
}

describe("StopsTableEntry", () => {
  beforeEach(() => { vi.resetAllMocks(); });

  it("表示中の停留所を最初から直接編集でき、Excel範囲を貼り付けて反映する", async () => {
    const result = {
      created: 0, updated: 2, errors: [],
      items: [
        { row: 1, action: "update", version: 3, values: { stop_id: "S1", stop_name: "北口", stop_code: "01" }, errors: [] },
        { row: 2, action: "update", version: 6, values: { stop_id: "S2", stop_name: "南口", stop_code: "02" }, errors: [] },
      ],
    };
    vi.mocked(api.post).mockResolvedValue(result);
    const { applied } = renderEntry();
    const first = screen.getByRole("textbox", { name: "1行目 停留所名" });
    expect(first).toHaveValue("駅前");

    fireEvent.paste(first, { clipboardData: { getData: () => "北口\t誤ったID\t01\n" } });
    expect(screen.getByRole("alert")).toHaveTextContent("stop_id が既存行と一致しません");
    expect(first).toHaveValue("駅前");

    fireEvent.paste(first, { clipboardData: {
      getData: () => "stop_id\tstop_code\tstop_name\r\nS1\t01\t北口\r\nS2\t02\t南口\r\n",
    } });
    expect(first).toHaveValue("北口");
    const save = await screen.findByRole("button", { name: "この内容で反映（2 件）" });
    expect(api.post).toHaveBeenCalledTimes(1);
    fireEvent.click(save);
    await waitFor(() => expect(applied).toHaveBeenCalledOnce());
    expect(api.post).toHaveBeenLastCalledWith("/api/datasets/23/stops/table/apply", {
      rows: [
        { _pk: 10, _version: 2, stop_id: "S1", stop_name: "北口", stop_code: "01" },
        { _pk: 20, _version: 5, stop_id: "S2", stop_name: "南口", stop_code: "02" },
      ],
    });
  });

  it("検索0件では空の入力行を出さず、該当なしを表示する", () => {
    renderEntry({ visibleStops: [], allowBlankRows: false });
    expect(screen.queryByRole("textbox", { name: /停留所名/ })).toBeNull();
    expect(screen.getByText("条件に一致する停留所がありません。")).toBeInTheDocument();
  });

  it("地図で選んだ位置を行の緯度・経度へ入れ、取消では変えない", async () => {
    vi.mocked(api.post).mockResolvedValue({ created: 0, updated: 0, errors: [], items: [] });
    renderEntry({
      visibleStops: [
        { pk: 10, version: 2, stop_id: "ST", stop_name: "駅", stop_lat: 35.1, stop_lon: 139.1 },
        { pk: 20, version: 5, stop_id: "S2", stop_name: "のりば", parent_station: "ST" },
      ],
    });
    fireEvent.click(screen.getByRole("button", { name: "1行目 地図から選ぶ" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent(
      '[{"lat":35.1,"lon":139.1},null,"駅",10]',
    );
    fireEvent.click(screen.getByRole("button", { name: "中止" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("textbox", { name: "1行目 緯度" })).toHaveValue("35.1");

    // 座標が無い行は親の位置から始める
    fireEvent.click(screen.getByRole("button", { name: "2行目 地図から選ぶ" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent(
      '[null,{"lat":35.1,"lon":139.1},"のりば",20]',
    );
    fireEvent.click(screen.getByRole("button", { name: "決定" }));
    const lat = screen.getByRole("textbox", { name: "2行目 緯度" });
    expect(lat).toHaveValue("35.5");
    expect(lat).toHaveFocus();
    expect(screen.getByRole("textbox", { name: "2行目 経度" })).toHaveValue("139.25");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Enter で行を確定し、次の行を追加して同じ列にフォーカスする", async () => {
    const preview = {
      created: 1, updated: 0, errors: [],
      items: [
        { row: 1, action: "create", values: { stop_id: "3", stop_name: "新停留所", stop_code: null, stop_lat: 35.68, stop_lon: 139.76, location_type: 0 }, errors: [] },
      ],
    };
    const applied = {
      created: 1, updated: 0, errors: [],
      items: [
        {
          row: 1,
          action: "create",
          pk: 30,
          version: 1,
          stop_id: "3",
          stop_name: "新停留所",
          values: { stop_id: "3", stop_name: "新停留所", stop_code: null, stop_lat: 35.68, stop_lon: 139.76, location_type: 0 },
          errors: [],
        },
      ],
    };
    vi.mocked(api.post).mockImplementation((url: string) =>
      Promise.resolve(url.endsWith("/preview") ? preview : applied),
    );
    const { applied: onApplied } = renderEntry({ visibleStops: [] });
    const name = screen.getByRole("textbox", { name: "1行目 停留所名" });
    fireEvent.change(name, { target: { value: "新停留所" } });
    fireEvent.keyDown(name, { key: "Enter", code: "Enter" });
    await waitFor(() => expect(onApplied).toHaveBeenCalledOnce());
    expect(api.post).toHaveBeenLastCalledWith("/api/datasets/23/stops/table/apply", {
      rows: [{ stop_name: "新停留所" }],
    });
    const next = screen.getByRole("textbox", { name: "2行目 停留所名" });
    await waitFor(() => expect(next).toHaveFocus());
    expect(screen.getByRole("textbox", { name: "1行目 stop_id" })).toHaveValue("3");
  });

  it("stop_access は選択式で、既存行の消去を null で送れる", async () => {
    const preview = {
      created: 0,
      updated: 1,
      errors: [],
      items: [
        {
          row: 1,
          action: "update",
          version: 3,
          values: { stop_id: "S1", stop_name: "駅前", stop_access: null },
          errors: [],
        },
      ],
    };
    const applied = {
      created: 0,
      updated: 1,
      errors: [],
      items: [
        {
          row: 1,
          action: "update",
          pk: 10,
          version: 3,
          stop_id: "S1",
          stop_name: "駅前",
          values: { stop_id: "S1", stop_name: "駅前", stop_access: null },
          errors: [],
        },
      ],
    };
    vi.mocked(api.post).mockImplementation((url: string) =>
      Promise.resolve(url.endsWith("/preview") ? preview : applied),
    );
    const { applied: onApplied } = renderEntry({
      visibleStops: [
        { pk: 10, version: 2, stop_id: "S1", stop_name: "駅前", stop_access: 1 },
      ],
    });

    const select = screen.getByRole("combobox", { name: "1行目 アクセス" });
    expect(select).toHaveValue("1");
    fireEvent.change(select, { target: { value: "" } });

    await waitFor(
      () =>
        expect(api.post).toHaveBeenCalledWith("/api/datasets/23/stops/table/preview", {
          rows: [{ _pk: 10, _version: 2, stop_id: "S1", stop_access: null }],
        }),
      { timeout: 1500 },
    );
    const save = await screen.findByRole("button", {
      name: "この内容で反映（1 件）",
    });
    fireEvent.click(save);
    await waitFor(() => expect(onApplied).toHaveBeenCalledOnce());
    expect(api.post).toHaveBeenLastCalledWith("/api/datasets/23/stops/table/apply", {
      rows: [{ _pk: 10, _version: 2, stop_id: "S1", stop_access: null }],
    });
  });

  it("空の Dataset では新しい行を直接入力でき、自動設定値を確認して作成する", async () => {
    const preview = {
      created: 1, updated: 0, errors: [],
      items: [
        { row: 1, action: "create", values: { stop_id: "3", stop_name: "新停留所", stop_code: null, stop_lat: 35.68, stop_lon: 139.76, location_type: 0 }, errors: [] },
      ],
    };
    vi.mocked(api.post).mockResolvedValue(preview);
    const { applied } = renderEntry({ visibleStops: [] });
    const name = screen.getByRole("textbox", { name: "1行目 停留所名" });
    fireEvent.change(name, { target: { value: "新停留所" } });
    await waitFor(() => expect(screen.getByRole("textbox", { name: "1行目 stop_id" })).toHaveAttribute("placeholder", "3"));
    const save = await screen.findByRole("button", { name: "この内容で反映（1 件）" });
    fireEvent.click(save);
    await waitFor(() => expect(applied).toHaveBeenCalledOnce());
    expect(api.post).toHaveBeenLastCalledWith("/api/datasets/23/stops/table/apply", {
      rows: [{ stop_name: "新停留所" }],
    });
  });
});
