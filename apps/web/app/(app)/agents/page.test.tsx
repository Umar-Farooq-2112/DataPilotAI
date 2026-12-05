import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api-client/agents", () => ({
  ApiError: class ApiError extends Error {
    code = "error";
  },
  listAgents: vi.fn(async () => [
    {
      id: "agt_1",
      name: "Pricing agent",
      connection_id: "conn_1",
      status: "live",
      current_workflow: null,
      trigger: null,
    },
  ]),
  createAgent: vi.fn(),
  validateWorkflow: vi.fn(),
}));

vi.mock("@/lib/api-client/connections", () => ({
  listConnections: vi.fn(async () => []),
}));

vi.mock("@/lib/api-client/costs", () => ({
  getCosts: vi.fn(async () => ({ groups: [] })),
}));

import AgentsPage from "./page";

describe("AgentsPage (SPEC-016 R14: canvas is the primary agent surface)", () => {
  it("links each agent row to its canvas route, not the old overview page", async () => {
    render(<AgentsPage />);

    const link = await waitFor(() => screen.getByText("Pricing agent"));
    expect(link.closest("a")).toHaveAttribute("href", "/agents/agt_1/canvas");
  });
});
