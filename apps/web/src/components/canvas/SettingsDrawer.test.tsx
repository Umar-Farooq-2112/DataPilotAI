import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { AgentOut } from "@/lib/api-client/agents";

const runAgent = vi.fn(async (_id: string, _body: { input: Record<string, unknown> }) => ({
  run_id: "run_123",
}));
vi.mock("@/lib/api-client/agents", () => ({
  ApiError: class ApiError extends Error {
    code = "error";
  },
  runAgent: (id: string, body: { input: Record<string, unknown> }) => runAgent(id, body),
}));

import { SettingsDrawer } from "./SettingsDrawer";

const agent: AgentOut = {
  id: "agt_1",
  name: "Test agent",
  connection_id: "conn_1",
  status: "live",
  current_workflow: null,
  trigger: null,
};

describe("SettingsDrawer (SPEC-016 R14)", () => {
  it("shows name/connection info and the publish/pause/resume action for the agent's status", () => {
    const onPause = vi.fn();
    render(
      <SettingsDrawer
        agentId="agt_1"
        agent={agent}
        onClose={vi.fn()}
        onPublish={vi.fn()}
        onPause={onPause}
        onResume={vi.fn()}
      />,
    );

    expect(screen.getByDisplayValue("Test agent")).toBeInTheDocument();
    expect(screen.getByText("conn_1")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Pause"));
    expect(onPause).toHaveBeenCalled();
  });

  it("runs the manual run flow via the Run now button", async () => {
    render(
      <SettingsDrawer
        agentId="agt_1"
        agent={agent}
        onClose={vi.fn()}
        onPublish={vi.fn()}
        onPause={vi.fn()}
        onResume={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByText("Run now"));
    await waitFor(() => expect(screen.getByText("Started run run_123.")).toBeInTheDocument());
    expect(runAgent).toHaveBeenCalledWith("agt_1", { input: {} });
  });

  it("links to the old agent detail page for full history", () => {
    render(
      <SettingsDrawer
        agentId="agt_1"
        agent={agent}
        onClose={vi.fn()}
        onPublish={vi.fn()}
        onPause={vi.fn()}
        onResume={vi.fn()}
      />,
    );

    const link = screen.getByTestId("settings-drawer-full-history-link");
    expect(link).toHaveAttribute("href", "/agents/agt_1");
  });

  it("closes via its Close button", () => {
    const onClose = vi.fn();
    render(
      <SettingsDrawer
        agentId="agt_1"
        agent={agent}
        onClose={onClose}
        onPublish={vi.fn()}
        onPause={vi.fn()}
        onResume={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("Close"));
    expect(onClose).toHaveBeenCalled();
  });
});
