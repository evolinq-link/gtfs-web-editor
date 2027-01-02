import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../i18n/provider";
import { ReferencePicker } from "./ReferencePicker";

const apiGet = vi.fn<(path: string) => Promise<unknown>>();

vi.mock("../../api/client", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  api: { get: (path: string) => apiGet(path) },
}));

function agencySpec() {
  return {
    table: "agency",
    gtfs_file: "agency.txt",
    virtual: false,
    resource: "agency",
    group: "agency",
    tier: "A",
    file_requirement: "必須",
    label: "事業者",
    description: "",
    editable: true,
    single_row: false,
    legacy_jp: false,
    menu_hidden: false,
    primary_gtfs_id: "agency_id",
    keyword_search_columns: ["agency_id", "agency_name"],
    display_column: "agency_name",
    display_is_name: true,
    keyset_only: false,
    has_geometry: false,
    default_sort: [],
    columns: [],
    reading_fields: [],
  };
}

function renderPicker(value = "") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <MemoryRouter>
          <ReferencePicker
            datasetId={1}
            table="agency"
            emit="pk"
            value={value}
            onChange={() => {}}
          />
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  window.localStorage.setItem("gtfs-server.lang", "ja");
  apiGet.mockImplementation((path) => {
    if (path.endsWith("/api/spec/tables")) {
      return Promise.resolve({ profile: "gtfs_jp_4", tables: [agencySpec()] });
    }
    if (path.endsWith("/api/datasets/1/agency/18")) {
      return Promise.resolve({
        pk: 18,
        agency_id: "",
        agency_name: "おおたシティバス",
      });
    }
    return Promise.resolve({ items: [] });
  });
});

describe("ReferencePicker", () => {
  it("フォーカスしただけでは候補を開かない", () => {
    renderPicker();
    const input = screen.getByRole("textbox");
    fireEvent.focus(input);
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("pk の値が入っていても内部 pk ではなく参照先の名前を表示する", async () => {
    renderPicker("18");
    expect(await screen.findByDisplayValue("おおたシティバス")).toBeInTheDocument();
    expect(screen.queryByDisplayValue("#18")).toBeNull();
    expect(screen.queryByText(/#18/)).toBeNull();
  });

  it("候補取得中は「該当なし」ではなく検索中を表示する", async () => {
    const resolvers: Array<() => void> = [];
    apiGet.mockImplementation((path) => {
      if (path.endsWith("/api/spec/tables")) {
        return Promise.resolve({ profile: "gtfs_jp_4", tables: [agencySpec()] });
      }
      return new Promise((resolve) => {
        resolvers.push(() => resolve({ items: [] }));
      });
    });
    renderPicker();
    await act(async () => {
      await Promise.resolve();
    });
    const input = screen.getByRole("textbox");
    fireEvent.click(input);
    expect(await screen.findByText("検索中…")).toBeInTheDocument();
    expect(screen.queryByText(/該当なし/)).toBeNull();

    act(() => {
      for (const resolve of resolvers) resolve();
    });
    expect(await screen.findByText(/該当なし/)).toBeInTheDocument();
  });
});
