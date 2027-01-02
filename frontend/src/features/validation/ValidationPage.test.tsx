import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../i18n/provider";
import { ValidationPage } from "./ValidationPage";

const get = vi.fn<(path: string) => Promise<unknown>>();
const post = vi.fn<(path: string, body: unknown) => Promise<unknown>>();

vi.mock("../../api/client", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  api: {
    get: (path: string) => get(path),
    post: (path: string, body: unknown) => post(path, body),
  },
}));

vi.mock("../../components/toastContext", () => ({
  useToast: () => ({ showError: vi.fn(), showSuccess: vi.fn() }),
}));

vi.mock("../datasets/useDatasets", () => ({
  useDatasetSummary: () => ({
    data: { dataset: { permissions: { edit_gtfs: true } } },
  }),
}));

vi.mock("../imports/useImport", () => ({
  useJob: () => ({ data: undefined }),
}));

const PROFILES = {
  profiles: [
    { name: "gtfs_jp_4", label: "GTFS-JP 第4.0版（2026年3月）", file_count: 20 },
    { name: "gtfs_jp_3", label: "GTFS-JP 第3版（2021年7月）", file_count: 20 },
    { name: "international", label: "GTFS 国際標準", file_count: 19 },
  ],
  default_profile: "gtfs_jp_4",
};

const LATEST_RUN = {
  id: 10,
  dataset_id: 1,
  trigger: "manual",
  profile: "gtfs_jp_4",
  validator_version: "test",
  external_validator: null,
  started_at: "2027-01-02T00:00:00Z",
  finished_at: "2027-01-02T00:00:01Z",
  error_count: 0,
  warning_count: 0,
  info_count: 0,
  truncated_codes: [],
  by_code: [],
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <MemoryRouter initialEntries={["/datasets/1/validation"]}>
          <Routes>
            <Route path="/datasets/:ds/validation" element={<ValidationPage />} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  window.localStorage.setItem("gtfs-server.lang", "ja");
  get.mockImplementation((path: string) => {
    if (path.endsWith("/validation/latest")) return Promise.resolve(LATEST_RUN);
    if (path.endsWith("/validation/runs")) {
      return Promise.resolve({ items: [LATEST_RUN], total: 1, page: 1, page_size: 10, has_more: false });
    }
    if (path.includes("/validation/runs/")) {
      return Promise.resolve({ items: [], total: 0, page: 1, page_size: 50, has_more: false });
    }
    if (path === "/api/spec/profiles") return Promise.resolve(PROFILES);
    if (path === "/api/spec/tables") return Promise.resolve({ profile: "gtfs_jp_4", tables: [] });
    return Promise.reject(new Error(`unexpected GET ${path}`));
  });
  post.mockResolvedValue({ job_id: 99 });
});

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("ValidationPage の規格選択", () => {
  it("既定は GTFS-JP 第4.0版で、選んだ規格を再チェックに渡す", async () => {
    renderPage();

    const select = await screen.findByLabelText("チェックする規格");
    expect(select).toHaveValue("gtfs_jp_4");
    await waitFor(() => {
      expect(screen.getByRole("option", { name: "GTFS-JP 第3版（2021年7月）" })).toBeInTheDocument();
    });

    fireEvent.change(select, { target: { value: "gtfs_jp_3" } });
    fireEvent.click(screen.getByRole("button", { name: "再チェックする" }));

    await waitFor(() => {
      expect(post).toHaveBeenCalledWith("/api/datasets/1/validation/runs", {
        profile: "gtfs_jp_3",
      });
    });
  });
});
