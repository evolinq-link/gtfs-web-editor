import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CalendarOverviewCard } from "./CalendarOverviewCard";

const apiGet = vi.fn<(path: string) => Promise<unknown>>();

vi.mock("../../api/client", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  api: { get: (path: string) => apiGet(path) },
}));

vi.mock("../../components/toastContext", () => ({
  useToast: () => ({ showSuccess: vi.fn(), showError: vi.fn() }),
}));

function renderCard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <CalendarOverviewCard datasetId={1} readonly={false} canEdit={false} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function dateKey(date: Date): string {
  return `${date.getFullYear()}${String(date.getMonth() + 1).padStart(2, "0")}${String(
    date.getDate(),
  ).padStart(2, "0")}`;
}

beforeEach(() => {
  apiGet.mockImplementation((path) => {
    if (path.endsWith("/holidays")) return Promise.resolve({ items: [] });
    return new Promise(() => {});
  });
});

afterEach(() => {
  vi.resetAllMocks();
});

describe("CalendarOverviewCard", () => {
  it("読み込み中は全日を「運休」と表示せず、読み込み中を示す", () => {
    renderCard();

    expect(screen.getByText("運行日カレンダーを読み込み中…")).toBeInTheDocument();
    expect(screen.queryByText("運休")).toBeNull();
  });

  it("路線名がセル幅で折り返さない", async () => {
    const today = new Date();
    const key = dateKey(today);
    const routeName = "シティライナーおおた 新田線";
    apiGet.mockImplementation((path) => {
      if (path.endsWith("/holidays")) return Promise.resolve({ items: [] });
      if (path.includes("calendar-overview")) {
        return Promise.resolve({
          from: key,
          to: key,
          routes: [
            {
              pk: 1,
              route_id: "R1",
              name: routeName,
              trip_count: 3,
              service_pks: [10],
            },
          ],
          services: [{ pk: 10, service_id: "平日", version: 1 }],
          days: [
            {
              date: key,
              weekday: today.getDay(),
              services: [{ pk: 10, service_id: "平日", state: "calendar" }],
              routes: [
                {
                  pk: 1,
                  route_id: "R1",
                  name: routeName,
                  trip_count: 3,
                  service_pks: [10],
                },
              ],
              trip_count: 3,
            },
          ],
        });
      }
      return Promise.resolve({ items: [] });
    });
    renderCard();

    const label = await screen.findByTitle(routeName);
    expect(label).toHaveTextContent(routeName);
    expect(label).toHaveStyle({ whiteSpace: "nowrap" });
    expect(label.className).toContain("truncate");
  });
});
