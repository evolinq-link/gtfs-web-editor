import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../i18n/provider";
import { ExportPage } from "./ExportPage";

const listExports = vi.fn<(path: string) => Promise<unknown>>();

vi.mock("../../api/client", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  api: {
    get: (path: string) => listExports(path),
    post: vi.fn(),
    delete: vi.fn(),
  },
}));

vi.mock("../../components/toastContext", () => ({
  useToast: () => ({ showError: vi.fn(), showSuccess: vi.fn() }),
}));

vi.mock("../datasets/useDatasets", () => ({
  useDatasetSummary: () => ({
    data: {
      dataset: {
        permissions: { export: true },
        status: "ready",
        export_target_spec: "gtfs_jp_4",
      },
    },
  }),
}));

vi.mock("../imports/useImport", () => ({
  useJob: () => ({ data: undefined }),
}));

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <MemoryRouter initialEntries={["/datasets/1/export"]}>
          <Routes>
            <Route path="/datasets/:ds/export" element={<ExportPage />} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  window.localStorage.setItem("gtfs-server.lang", "ja");
});

afterEach(() => {
  vi.resetAllMocks();
  window.localStorage.clear();
});

describe("ExportPage の準拠表示", () => {
  it("出力履歴に準拠状態を表示し、対応範囲を明記する", async () => {
    listExports.mockResolvedValue([
      {
        id: 10,
        dataset_id: 1,
        target_spec: "gtfs_jp_4",
        status: "ready",
        filename: "feed.zip",
        byte_size: 1024,
        sha256: "abc123",
        file_counts: { "stops.txt": 1 },
        passthrough_files: [],
        validation_run_id: 3,
        error_count: 2,
        compliance_status: "errors",
        compliant: false,
        created_at: "2027-01-01T00:00:00Z",
      },
    ]);

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("非準拠（ERROR あり）")).toBeInTheDocument();
    });
    expect(screen.getByText(/対応範囲は GTFS-JP 第4.0版/)).toBeInTheDocument();
    expect(
      screen.getByText(/ERROR がある出力は準拠出力ではありません/),
    ).toBeInTheDocument();
  });
});
