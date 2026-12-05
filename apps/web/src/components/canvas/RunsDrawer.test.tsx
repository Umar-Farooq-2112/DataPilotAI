import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const listRuns = vi.fn(async (_filters?: { agent_id?: string; limit?: number }) => [
  { id: "run_1", agent_id: "agt_1", status: "succeeded", kind: "agent", mode: "live", trigger_type: "manual", cost_usd: 0, over_budget: false, started_at: null, ended_at: null, error: null, error_code: null, workflow_id: "wf_1" },
  { id: "run_2", agent_id: "agt_1", status: "failed", kind: "agent", mode: "live", trigger_type: "manual", cost_usd: 0, over_budget: false, started_at: null, ended_at: null, error: null, error_code: null, workflow_id: "wf_1" },
]);

vi.mock("@/lib/api-client/runs", () => ({
  listRuns: (filters: { agent_id?: string; limit?: number }) => listRuns(filters),
}));

import { RunsDrawer } from "./RunsDrawer";

describe("RunsDrawer (SPEC-016 R14)", () => {
  it("lists recent runs for the agent and lets one be selected/deselected", async () => {
    const onSelectRun = vi.fn();
    render(
      <RunsDrawer agentId="agt_1" selectedRunId={null} onSelectRun={onSelectRun} onClose={vi.fn()} />,
    );

    await waitFor(() => expect(screen.getByTestId("run-row-run_1")).toBeInTheDocument());
    expect(listRuns).toHaveBeenCalledWith({ agent_id: "agt_1", limit: 20 });

    fireEvent.click(screen.getByTestId("run-row-run_1"));
    expect(onSelectRun).toHaveBeenCalledWith("run_1");
  });

  it("deselects a run that's already selected", async () => {
    const onSelectRun = vi.fn();
    render(
      <RunsDrawer agentId="agt_1" selectedRunId="run_1" onSelectRun={onSelectRun} onClose={vi.fn()} />,
    );
    await waitFor(() => expect(screen.getByTestId("run-row-run_1")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("run-row-run_1"));
    expect(onSelectRun).toHaveBeenCalledWith(null);
  });

  it("closes via its Close button", () => {
    const onClose = vi.fn();
    render(
      <RunsDrawer agentId="agt_1" selectedRunId={null} onSelectRun={vi.fn()} onClose={onClose} />,
    );
    fireEvent.click(screen.getByText("Close"));
    expect(onClose).toHaveBeenCalled();
  });
});
