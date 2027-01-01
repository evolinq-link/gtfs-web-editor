import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import type { Job } from "../../api/types";
import { disabledReason } from "../../lib/permissionReason";
import { ImportProgressPanel } from "./ImportPieces";

const RUNNING_JOB: Job = {
  id: 1,
  type: "IMPORT_ZIP",
  status: "running",
  cancel_requested: false,
  dataset_id: 1,
  project_id: 1,
  params: {},
  progress: 40,
  step: "stops.txt を読み込み中",
  result: null,
  error_code: null,
  error_message: null,
  queued_at: "2026-10-07T00:00:00Z",
  started_at: "2026-10-07T00:00:01Z",
  finished_at: null,
};

function renderPanel(reason: string | null, onCancel = vi.fn()) {
  render(
    <MemoryRouter>
      <ImportProgressPanel job={RUNNING_JOB} onCancel={onCancel} cancelDisabledReason={reason} />
    </MemoryRouter>,
  );
  return { onCancel, button: screen.getByRole("button", { name: "中止" }) };
}

describe("ImportProgressPanel の「中止」", () => {
  it("権限が無ければ押せず、理由を出す（以前は押せて 403 になった）", async () => {
    const { button, onCancel } = renderPanel(disabledReason("edit_gtfs", false));
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", expect.stringContaining("Project の編集者以上"));
    await userEvent.click(button);
    expect(onCancel).not.toHaveBeenCalled();
  });

  it("権限があれば押せる", async () => {
    const { button, onCancel } = renderPanel(null);
    expect(button).toBeEnabled();
    await userEvent.click(button);
    expect(onCancel).toHaveBeenCalledOnce();
  });
});
