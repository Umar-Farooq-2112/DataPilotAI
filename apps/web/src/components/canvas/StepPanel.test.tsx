import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { StepOut } from "@/lib/api-client/runs";

const getStepPayload = vi.fn(async (_stepId: string, kind: "input" | "output") => ({
  payload: kind === "input" ? { sql: "SELECT 1" } : { rows: [{ one: 1 }] },
}));

vi.mock("@/lib/api-client/runs", () => ({
  ApiError: class ApiError extends Error {
    code = "error";
  },
  getStepPayload: (...args: [string, "input" | "output"]) => getStepPayload(...args),
}));

import { StepPanel } from "./StepPanel";

const step: StepOut = {
  id: "stp_1",
  parent_step_id: null,
  node_id: "find",
  node_type: "db_read",
  item_index: null,
  attempt: 1,
  status: "succeeded",
  branch: null,
  cost_usd: 0,
  started_at: null,
  ended_at: null,
  error: null,
  has_input: true,
  has_output: true,
  attempts: [],
  approval: null,
  undo: null,
};

describe("StepPanel (SPEC-016 R14: real input/output payloads, not a log stream)", () => {
  it("fetches and renders both the input and output payloads for the step", async () => {
    render(<StepPanel step={step} onClose={vi.fn()} />);

    await waitFor(() => expect(getStepPayload).toHaveBeenCalledWith("stp_1", "input"));
    expect(getStepPayload).toHaveBeenCalledWith("stp_1", "output");

    await waitFor(() => expect(screen.getByText('"SELECT 1"')).toBeInTheDocument());
    expect(screen.getByText("succeeded")).toBeInTheDocument();
  });

  it("shows the step's error when present, instead of only payloads", async () => {
    render(
      <StepPanel
        step={{ ...step, status: "failed", error: "connection refused", has_output: false }}
        onClose={vi.fn()}
      />,
    );
    await waitFor(() => expect(screen.getByText("connection refused")).toBeInTheDocument());
    expect(screen.getByText("No output payload recorded.")).toBeInTheDocument();
  });
});
