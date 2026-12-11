import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { McpEndpointCreateWizard } from "./McpEndpointCreateWizard";
import type { McpEndpointCreateRequest } from "@/lib/api-client/mcp";
import { ApiError } from "@/src/api/client";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/lib/api-client/connections", () => ({
  listConnections: vi.fn(async () => [
    { id: "conn_1", name: "Pagila", project_id: "prj_1", engine: "postgres", host: "h", port: 5432, database: "db", ssl_mode: "disable", status: "ready", last_tested_at: null, last_error: null, has_write_login: false },
  ]),
  getLatestSchemaSnapshot: vi.fn(async () => ({
    id: "snap_1",
    connection_id: "conn_1",
    content_hash: "abc",
    taken_at: "2026-01-01T00:00:00Z",
    snapshot: {
      tables: [
        { schema_name: "public", name: "orders", estimated_row_count: 10 },
        { schema_name: "public", name: "customers", estimated_row_count: 20 },
      ],
    },
  })),
  createSchemaSnapshot: vi.fn(),
}));

const createMcpEndpoint = vi.fn(async (_body: McpEndpointCreateRequest) => ({
  id: "ep_1",
  connection_id: "conn_1",
  name: "Support bot",
  enabled: true,
  url: "http://localhost:8001/mcp/ep_1",
  rate_limit_per_min: 60,
  read_tool_count: 2,
  write_tool_count: 0,
  created_at: "2026-01-01T00:00:00Z",
  tools: [],
  token: "dp_mcp_secret",
}));

const draftMcpEndpointTools = vi.fn();

vi.mock("@/lib/api-client/mcp", () => ({
  ApiError: class ApiError extends Error {},
  createMcpEndpoint: (arg: Parameters<typeof createMcpEndpoint>[0]) => createMcpEndpoint(arg),
  draftMcpEndpointTools: (...args: unknown[]) => draftMcpEndpointTools(...args),
}));

const analyzeConnection = vi.fn<(id: string) => Promise<{ run_id: string }>>(
  async () => ({ run_id: "run_1" }),
);

vi.mock("@/lib/api-client/knowledge-map", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api-client/knowledge-map")>()),
  analyzeConnection: (id: string) => analyzeConnection(id),
}));

function gateError(code: "analysis_required" | "analysis_in_progress") {
  return new ApiError(422, { code, message: code, details: [], request_id: "req_1" });
}

describe("McpEndpointCreateWizard", () => {
  beforeEach(() => {
    createMcpEndpoint.mockClear();
    draftMcpEndpointTools.mockClear();
    draftMcpEndpointTools.mockReset();
    analyzeConnection.mockClear();
  });

  it("walks connection -> tables -> prompt (skipped) -> options -> review and posts a valid request body", async () => {
    render(<McpEndpointCreateWizard />);

    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));

    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());
    fireEvent.click(screen.getByText("public.orders").closest("label")!.querySelector("input")!);
    fireEvent.click(screen.getByText("Next: describe tools"));
    fireEvent.click(screen.getByText("Skip - use selected tables only"));

    fireEvent.click(screen.getByText("Next: review"));
    fireEvent.click(screen.getByText("Create endpoint"));

    await waitFor(() => expect(createMcpEndpoint).toHaveBeenCalledTimes(1));
    expect(createMcpEndpoint).toHaveBeenCalledWith(
      expect.objectContaining({
        connection_id: "conn_1",
        tables: ["public.orders"],
        include_query_tool: false,
        acknowledge_write_tools: false,
      }),
    );
  });

  it("shows the one-time token and url with a copy-to-clipboard warning after create", async () => {
    Object.assign(navigator, { clipboard: { writeText: vi.fn() } });
    render(<McpEndpointCreateWizard />);

    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());
    fireEvent.click(screen.getByText("public.orders").closest("label")!.querySelector("input")!);
    fireEvent.click(screen.getByText("Next: describe tools"));
    fireEvent.click(screen.getByText("Skip - use selected tables only"));
    fireEvent.click(screen.getByText("Next: review"));
    fireEvent.click(screen.getByText("Create endpoint"));

    await waitFor(() => expect(screen.getByText("dp_mcp_secret")).toBeInTheDocument());
    expect(screen.getByText("http://localhost:8001/mcp/ep_1")).toBeInTheDocument();
    expect(screen.getByText(/shown only once/i)).toBeInTheDocument();

    const copyButtons = screen.getAllByText("Copy");
    fireEvent.click(copyButtons[1]);
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith("dp_mcp_secret"));
  });

  it("select all / deselect all toggle every table checkbox", async () => {
    render(<McpEndpointCreateWizard />);
    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());

    fireEvent.click(screen.getByText("Select all"));
    const checkboxes = screen
      .getAllByRole("checkbox")
      .filter((el) => el.closest("label")?.textContent?.includes("public."));
    expect(checkboxes.every((c) => (c as HTMLInputElement).checked)).toBe(true);

    fireEvent.click(screen.getByText("Deselect all"));
    expect(checkboxes.every((c) => !(c as HTMLInputElement).checked)).toBe(true);
  });

  it("lets the tables step be skipped entirely (zero tables selected is a valid path)", async () => {
    render(<McpEndpointCreateWizard />);
    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());

    const skipButton = screen.getByText("Skip - let AI pick tables");
    expect(skipButton).not.toBeDisabled();
    fireEvent.click(skipButton);
    expect(screen.getByText(/Describe what you want/i)).toBeInTheDocument();
  });

  it("the prompt step is skippable, going straight to the existing options/review flow", async () => {
    render(<McpEndpointCreateWizard />);
    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Skip - let AI pick tables"));

    fireEvent.click(screen.getByText("Skip - use selected tables only"));
    expect(screen.getByText(/run_read_query/)).toBeInTheDocument();
  });

  it("drafts tools from a prompt and sends only included tools, with kind set, on create", async () => {
    draftMcpEndpointTools.mockResolvedValueOnce({
      tools: [
        {
          name: "find_overdue_orders",
          description: "Finds overdue orders.",
          kind: "read",
          tables: ["public.orders"],
          max_rows: 50,
          columns: ["order_id"],
          write_policy: "always",
          enabled: true,
          params_schema: {},
          sql: "SELECT * FROM orders WHERE overdue",
          warnings: [],
        },
        {
          name: "mark_shipped",
          description: "Marks an order shipped.",
          kind: "write",
          tables: ["public.orders"],
          max_rows: 0,
          columns: [],
          write_policy: "always",
          enabled: true,
          params_schema: {},
          sql: "UPDATE orders SET status = 'shipped'",
          warnings: ["Writes to public.orders"],
        },
      ],
      tables_used: ["public.orders"],
      failed: [{ intent: "delete all orders", error: "destructive statement rejected" }],
    });

    render(<McpEndpointCreateWizard />);
    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Skip - let AI pick tables"));

    fireEvent.change(screen.getByPlaceholderText(/overdue orders/i), {
      target: { value: "find overdue orders and mark one shipped" },
    });
    fireEvent.click(screen.getByText("Draft tools with AI"));

    await waitFor(() => expect(draftMcpEndpointTools).toHaveBeenCalledWith({
      connection_id: "conn_1",
      tables: [],
      prompt: "find overdue orders and mark one shipped",
    }));

    expect(await screen.findByDisplayValue("find_overdue_orders")).toBeInTheDocument();
    expect(screen.getByDisplayValue("mark_shipped")).toBeInTheDocument();
    expect(screen.getByText("destructive statement rejected")).toBeInTheDocument();
    expect(screen.getByText("delete all orders")).toBeInTheDocument();

    // Exclude the write tool before creating.
    const includeCheckboxes = screen.getAllByText("Include").map(
      (label) => label.closest("label")!.querySelector("input")!,
    );
    fireEvent.click(includeCheckboxes[1]);

    fireEvent.click(screen.getByText("Create endpoint"));

    await waitFor(() => expect(createMcpEndpoint).toHaveBeenCalledTimes(1));
    expect(createMcpEndpoint).toHaveBeenCalledWith(
      expect.objectContaining({
        connection_id: "conn_1",
        tables: ["public.orders"],
        acknowledge_write_tools: false,
        tools: [
          expect.objectContaining({ name: "find_overdue_orders", kind: "read" }),
        ],
      }),
    );
  });

  it("keeps Create disabled until the delete acknowledgement is ticked when a drafted tool deletes", async () => {
    draftMcpEndpointTools.mockResolvedValueOnce({
      tools: [
        {
          name: "delete_order",
          description: "Deletes an order.",
          kind: "write",
          tables: ["public.orders"],
          max_rows: 0,
          columns: [],
          write_policy: "always",
          enabled: true,
          params_schema: {},
          sql: "DELETE FROM orders WHERE order_id = :order_id",
          warnings: [],
          effects: {
            kinds: ["delete"],
            tables_written: ["public.orders"],
            multi_statement: false,
            multi_row: false,
            cascades_to: [],
            undo: "full",
          },
        },
      ],
      tables_used: ["public.orders"],
      failed: [],
    });
    render(<McpEndpointCreateWizard />);
    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Skip - let AI pick tables"));
    fireEvent.change(screen.getByPlaceholderText(/overdue orders/i), { target: { value: "delete orders" } });
    fireEvent.click(screen.getByText("Draft tools with AI"));

    expect(await screen.findByText("Deletes")).toBeInTheDocument();
    const create = screen.getByText("Create endpoint").closest("button")!;
    expect(create).toBeDisabled();
    fireEvent.click(screen.getByLabelText("I understand these tools can delete data"));
    expect(create).not.toBeDisabled();
    fireEvent.click(create);

    await waitFor(() => expect(createMcpEndpoint).toHaveBeenCalledTimes(1));
    expect(createMcpEndpoint).toHaveBeenCalledWith(
      expect.objectContaining({ acknowledge_write_tools: true, acknowledge_delete_tools: true }),
    );
  });

  it("SPEC-018: a draft blocked by analysis_required offers 'Analyze now', then lets the user retry", async () => {
    draftMcpEndpointTools
      .mockRejectedValueOnce(gateError("analysis_required"))
      .mockResolvedValueOnce({ tools: [], tables_used: [], failed: [] });

    render(<McpEndpointCreateWizard />);
    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Skip - let AI pick tables"));
    fireEvent.change(screen.getByPlaceholderText(/overdue orders/i), {
      target: { value: "find overdue orders" },
    });
    fireEvent.click(screen.getByText("Draft tools with AI"));

    expect(await screen.findByText(/hasn't been analyzed yet/)).toBeInTheDocument();
    expect(screen.queryByText(/analysis_required/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Analyze now"));

    await waitFor(() => expect(analyzeConnection).toHaveBeenCalledWith("conn_1"));
    expect(await screen.findByText(/Analysis is running/)).toBeInTheDocument();

    fireEvent.click(screen.getByText("Draft tools with AI"));
    await waitFor(() => expect(draftMcpEndpointTools).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Reviewing AI-drafted tools")).toBeInTheDocument();
  });

  it("SPEC-018: a create blocked by analysis_in_progress shows the waiting message with no action", async () => {
    createMcpEndpoint.mockRejectedValueOnce(gateError("analysis_in_progress"));

    render(<McpEndpointCreateWizard />);
    await waitFor(() => expect(screen.getByText("Pagila")).toBeInTheDocument());
    fireEvent.click(screen.getByText("Next: pick tables"));
    await waitFor(() => expect(screen.getByText("public.orders")).toBeInTheDocument());
    fireEvent.click(screen.getByText("public.orders").closest("label")!.querySelector("input")!);
    fireEvent.click(screen.getByText("Next: describe tools"));
    fireEvent.click(screen.getByText("Skip - use selected tables only"));
    fireEvent.click(screen.getByText("Next: review"));
    fireEvent.click(screen.getByText("Create endpoint"));

    expect(
      await screen.findByText(/Analysis is running - this will be ready shortly/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Analyze now")).not.toBeInTheDocument();
  });
});
