import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { McpEndpointsList } from "./McpEndpointsList";

vi.mock("@/lib/api-client/connections", () => ({
  listConnections: vi.fn(async () => [
    { id: "conn_1", name: "Pagila", project_id: "prj_1", engine: "postgres", host: "h", port: 5432, database: "db", ssl_mode: "disable", status: "ready", last_tested_at: null, last_error: null, has_write_login: false },
  ]),
}));

vi.mock("@/lib/api-client/mcp", () => ({
  listMcpEndpoints: vi.fn(async () => [
    {
      id: "ep_1",
      connection_id: "conn_1",
      name: "Support bot",
      enabled: true,
      url: "http://localhost:8001/mcp/ep_1",
      rate_limit_per_min: 60,
      read_tool_count: 3,
      write_tool_count: 1,
      created_at: "2026-01-01T00:00:00Z",
    },
  ]),
}));

function renderList() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <McpEndpointsList />
    </QueryClientProvider>,
  );
}

describe("McpEndpointsList", () => {
  it("renders each endpoint with its connection name, status and tool counts", async () => {
    renderList();
    await waitFor(() => expect(screen.getByText("Support bot")).toBeInTheDocument());
    expect(screen.getByText("Pagila")).toBeInTheDocument();
    expect(screen.getByText("Enabled")).toBeInTheDocument();
    expect(screen.getByText("3 read tools")).toBeInTheDocument();
    expect(screen.getByText("1 write tools")).toBeInTheDocument();
  });

  it("shows a prominent New endpoint action", async () => {
    renderList();
    await waitFor(() => expect(screen.getByText("Support bot")).toBeInTheDocument());
    expect(screen.getAllByText("New endpoint").length).toBeGreaterThan(0);
  });
});
