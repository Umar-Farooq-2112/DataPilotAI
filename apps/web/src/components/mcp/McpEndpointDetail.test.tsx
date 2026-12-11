import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { McpEndpointDetail } from "./McpEndpointDetail";
import type { McpEndpointDetailOut, TestCallResponse } from "@/lib/api-client/mcp";
import { ApiError } from "@/src/api/client";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

const detail: McpEndpointDetailOut = {
  id: "ep_1",
  connection_id: "conn_1",
  name: "Support bot",
  enabled: true,
  url: "http://localhost:8001/mcp/ep_1",
  rate_limit_per_min: 60,
  read_tool_count: 1,
  write_tool_count: 1,
  created_at: "2026-01-01T00:00:00Z",
  tools: [
    {
      name: "get_orders",
      description: "Gets one order by primary key.",
      kind: "read",
      tables: ["public.orders"],
      max_rows: 1,
      columns: ["order_id", "status"],
      write_policy: "always",
      enabled: true,
      params_schema: {},
      sql: "SELECT ...",
      warnings: ["no knowledge map: PII detection did not run"],
    },
    {
      name: "update_order_status",
      description: "Updates an order's status.",
      kind: "write",
      tables: ["public.orders"],
      max_rows: 0,
      columns: [],
      write_policy: "always",
      enabled: true,
      params_schema: {},
      sql: "UPDATE ...",
      warnings: [],
    },
  ],
};

const getMcpEndpoint = vi.fn(async () => detail);
const listMcpCalls = vi.fn(async () => ({
  calls: [
    {
      id: "mcp_1",
      tool: "get_orders",
      source: "ui",
      status: "ok",
      duration_ms: 12,
      row_count: 1,
      error_code: null,
      created_at: "2026-01-01T00:00:00Z",
    },
  ],
  next_before_id: "mcp_0",
}));
const testCallMcpEndpoint = vi.fn(
  async (): Promise<TestCallResponse> => ({
    status: "ok",
    rows: [[1, "shipped"]],
    columns: ["order_id", "status"],
    row_count: 1,
    truncated: false,
    duration_ms: 5,
  }),
);
const patchMcpEndpoint = vi.fn(async () => detail);
const draftMcpEndpointTools = vi.fn();
const setEndpointWebhook = vi.fn(async () => detail);
const removeEndpointWebhook = vi.fn(async () => detail);
const setToolWebhook = vi.fn(async () => detail);
const removeToolWebhook = vi.fn(async () => detail);

vi.mock("@/lib/api-client/mcp", () => ({
  ApiError: class ApiError extends Error {},
  getMcpEndpoint: (...args: unknown[]) => getMcpEndpoint(...(args as [])),
  listMcpCalls: (...args: unknown[]) => listMcpCalls(...(args as [])),
  testCallMcpEndpoint: (...args: unknown[]) => testCallMcpEndpoint(...(args as [])),
  patchMcpEndpoint: (...args: unknown[]) => patchMcpEndpoint(...(args as [])),
  draftMcpEndpointTools: (...args: unknown[]) => draftMcpEndpointTools(...args),
  rotateMcpEndpointToken: vi.fn(),
  deleteMcpEndpoint: vi.fn(),
  setEndpointWebhook: (...args: unknown[]) => setEndpointWebhook(...(args as [])),
  removeEndpointWebhook: (...args: unknown[]) => removeEndpointWebhook(...(args as [])),
  setToolWebhook: (...args: unknown[]) => setToolWebhook(...(args as [])),
  removeToolWebhook: (...args: unknown[]) => removeToolWebhook(...(args as [])),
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

function renderDetail() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <McpEndpointDetail id="ep_1" />
    </QueryClientProvider>,
  );
}

describe("McpEndpointDetail", () => {
  beforeEach(() => {
    getMcpEndpoint.mockClear();
    listMcpCalls.mockClear();
    testCallMcpEndpoint.mockClear();
    patchMcpEndpoint.mockClear();
    draftMcpEndpointTools.mockClear();
    draftMcpEndpointTools.mockReset();
    setEndpointWebhook.mockClear();
    removeEndpointWebhook.mockClear();
    setToolWebhook.mockClear();
    removeToolWebhook.mockClear();
    analyzeConnection.mockClear();
    Object.assign(navigator, { clipboard: { writeText: vi.fn() } });
  });

  it("renders read and write tools in distinct groups with warnings visible", async () => {
    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));
    expect(screen.getByText("Read tools")).toBeInTheDocument();
    expect(screen.getByText("Write tools")).toBeInTheDocument();
    expect(screen.getByText("update_order_status")).toBeInTheDocument();
    expect(screen.getByText("no knowledge map: PII detection did not run")).toBeInTheDocument();
    expect(screen.getByText("1 warning")).toBeInTheDocument();
  });

  it("runs a test-call against the selected tool and renders the result", async () => {
    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));

    const select = screen.getAllByRole("combobox")[0];
    fireEvent.change(select, { target: { value: "get_orders" } });
    fireEvent.click(screen.getByText("Run"));

    await waitFor(() => expect(testCallMcpEndpoint).toHaveBeenCalledWith("ep_1", { tool: "get_orders", arguments: {} }));
    expect(await screen.findByText("Status: ok")).toBeInTheDocument();
    expect(screen.getByText('"shipped"')).toBeInTheDocument();
    expect(screen.getByText("Raw request/response")).toBeInTheDocument();
    expect(screen.getByText('"get_orders"')).toBeInTheDocument();
  });

  const multiTool: McpEndpointDetailOut["tools"][number] = {
    name: "delete_customer",
    description: "Deletes a customer and its orders.",
    kind: "write",
    tables: ["public.customers", "public.orders"],
    max_rows: 0,
    columns: [],
    write_policy: "always",
    enabled: true,
    params_schema: {},
    sql: "",
    warnings: [],
    steps: [
      { sql: "INSERT INTO audit(who) VALUES (:who) RETURNING id", refs: {} },
      {
        sql: "DELETE FROM orders WHERE audit_id = :audit_id",
        refs: { audit_id: { step: 1, column: "id" } },
      },
    ],
    effects: {
      kinds: ["insert", "delete"],
      tables_written: ["public.audit", "public.orders"],
      multi_statement: true,
      multi_row: true,
      cascades_to: ["public.order_lines"],
      undo: "partial",
    },
  };

  it("ToolCard renders numbered read-only statements with refs, and no inline SQL edit", async () => {
    getMcpEndpoint.mockResolvedValueOnce({ ...detail, tools: [...detail.tools, multiTool] });
    renderDetail();
    expect(await screen.findByText("Statement 1")).toBeInTheDocument();
    expect(screen.getByText("Statement 2")).toBeInTheDocument();
    expect(screen.getByText(/audit_id <- statement 1's id/)).toBeInTheDocument();
    // get_orders and update_order_status keep their Edit SQL button; the multi-statement tool has none.
    expect(screen.getAllByText("Edit SQL")).toHaveLength(2);
  });

  it("ToolCard renders effect badges", async () => {
    getMcpEndpoint.mockResolvedValueOnce({ ...detail, tools: [...detail.tools, multiTool] });
    renderDetail();
    expect(await screen.findByText("Deletes")).toBeInTheDocument();
    expect(screen.getByText("Many rows")).toBeInTheDocument();
    expect(screen.getByText("2 tables")).toBeInTheDocument();
    expect(screen.getByText("Cascades into public.order_lines")).toBeInTheDocument();
    expect(screen.getByText("Undo partial")).toBeInTheDocument();
  });

  it("test-call panel lists per-step status and affected rows", async () => {
    testCallMcpEndpoint.mockResolvedValueOnce({
      status: "ok",
      duration_ms: 5,
      steps: [
        { index: 1, node_id: "write_1", status: "ok", affected_rows: 1 },
        { index: 2, node_id: "write_2", status: "ok", affected_rows: 3 },
      ],
    });
    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "update_order_status" } });
    fireEvent.click(screen.getByText("Run"));
    expect(await screen.findByText("Statement 1: ok, 1 row(s) affected")).toBeInTheDocument();
    expect(screen.getByText("Statement 2: ok, 3 row(s) affected")).toBeInTheDocument();
  });

  it("apply-draft requires the delete acknowledgement and sends it only when ticked", async () => {
    draftMcpEndpointTools.mockResolvedValueOnce({
      tools: [multiTool],
      tables_used: [],
      failed: [],
    });
    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));
    fireEvent.click(screen.getByText("Edit with AI"));
    fireEvent.change(screen.getByPlaceholderText(/cancels an order/i), { target: { value: "x" } });
    fireEvent.click(screen.getByText("Send"));
    const apply = (await screen.findByText("Apply changes")).closest("button")!;
    expect(apply).toBeDisabled();
    fireEvent.click(screen.getByLabelText("I understand these tools can delete data"));
    expect(apply).not.toBeDisabled();
    fireEvent.click(apply);
    await waitFor(() =>
      expect(patchMcpEndpoint).toHaveBeenCalledWith(
        "ep_1",
        expect.objectContaining({
          acknowledge_delete_tools: true,
          tools: [expect.objectContaining({ name: "delete_customer", steps: multiTool.steps })],
        }),
      ),
    );
  });

  it("Edit SQL on a deleting tool needs the acknowledgement and sends it", async () => {
    const delTool = {
      ...detail.tools[1],
      name: "remove_order",
      sql: "DELETE FROM orders WHERE id = :id",
      effects: {
        kinds: ["delete" as const],
        tables_written: ["public.orders"],
        multi_statement: false,
        multi_row: false,
        cascades_to: [],
        undo: "full" as const,
      },
    };
    getMcpEndpoint.mockResolvedValueOnce({ ...detail, tools: [detail.tools[0], delTool] });
    renderDetail();
    await screen.findByText("remove_order");
    fireEvent.click(screen.getAllByText("Edit SQL")[1]);
    const save = screen.getAllByText("Save").at(-1)!.closest("button")!;
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByLabelText("I understand these tools can delete data"));
    expect(save).not.toBeDisabled();
    fireEvent.click(save);
    await waitFor(() =>
      expect(patchMcpEndpoint).toHaveBeenCalledWith(
        "ep_1",
        expect.objectContaining({ acknowledge_delete_tools: true }),
      ),
    );
  });

  it("paginates the calls log using next_before_id", async () => {
    renderDetail();
    await waitFor(() => expect(listMcpCalls).toHaveBeenCalledWith("ep_1", { before_id: undefined }));

    const olderButton = await screen.findByText("Older");
    fireEvent.click(olderButton);

    await waitFor(() => expect(listMcpCalls).toHaveBeenCalledWith("ep_1", { before_id: "mcp_0" }));
  });

  it("edits a tool's SQL and saves it through the PATCH tools path", async () => {
    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));

    const editButtons = screen.getAllByText("Edit SQL");
    fireEvent.click(editButtons[0]);

    const sqlBox = screen.getByDisplayValue("SELECT ...");
    fireEvent.change(sqlBox, { target: { value: "SELECT 1" } });
    const saveButtons = screen.getAllByText("Save");
    fireEvent.click(saveButtons[saveButtons.length - 1]);

    await waitFor(() =>
      expect(patchMcpEndpoint).toHaveBeenCalledWith("ep_1", {
        tools: [
          expect.objectContaining({ name: "get_orders", sql: "SELECT 1", kind: "read" }),
        ],
      }),
    );
  });

  it("'Try this tool' selects that tool in the Try it console", async () => {
    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));

    const tryButtons = screen.getAllByText("Try this tool");
    fireEvent.click(tryButtons[0]);

    const select = screen.getAllByRole("combobox")[0] as HTMLSelectElement;
    expect(select.value).toBe("get_orders");
  });

  it("'Edit with prompt' calls draft with existing_endpoint_id and applies the reviewed tools via PATCH", async () => {
    draftMcpEndpointTools.mockResolvedValueOnce({
      tools: [
        {
          name: "cancel_order",
          description: "Cancels an order.",
          kind: "write",
          tables: ["public.orders"],
          max_rows: 0,
          columns: [],
          write_policy: "always",
          enabled: true,
          params_schema: {},
          sql: "UPDATE orders SET status = 'cancelled'",
          warnings: [],
        },
      ],
      tables_used: ["public.orders"],
      failed: [],
    });

    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));

    fireEvent.click(screen.getByText("Edit with AI"));
    fireEvent.change(screen.getByPlaceholderText(/cancels an order/i), {
      target: { value: "also add a tool that cancels an order" },
    });
    fireEvent.click(screen.getByText("Send"));

    await waitFor(() =>
      expect(draftMcpEndpointTools).toHaveBeenCalledWith({
        connection_id: "conn_1",
        prompt: "also add a tool that cancels an order",
        existing_endpoint_id: "ep_1",
      }),
    );

    expect(await screen.findByDisplayValue("cancel_order")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Apply changes"));

    await waitFor(() =>
      expect(patchMcpEndpoint).toHaveBeenCalledWith("ep_1", {
        tools: [expect.objectContaining({ name: "cancel_order", kind: "write" })],
      }),
    );
  });

  it("'Edit with prompt' can draft a tool removal and applies it via PATCH's remove_tools", async () => {
    draftMcpEndpointTools.mockResolvedValueOnce({
      tools: [],
      tables_used: [],
      failed: [],
      deletions: ["get_orders"],
      message: "",
    });

    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));

    fireEvent.click(screen.getByText("Edit with AI"));
    fireEvent.change(screen.getByPlaceholderText(/cancels an order/i), {
      target: { value: "remove this tool: get_orders" },
    });
    fireEvent.click(screen.getByText("Send"));

    expect(await screen.findByText("remove")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Apply changes"));

    await waitFor(() =>
      expect(patchMcpEndpoint).toHaveBeenCalledWith("ep_1", {
        tools: [],
        remove_tools: ["get_orders"],
      }),
    );
  });

  it("shows the model's own message instead of hiding an empty draft", async () => {
    draftMcpEndpointTools.mockResolvedValueOnce({
      tools: [],
      tables_used: [],
      failed: [],
      deletions: [],
      message: "Changing the rate limit isn't a tool; use this endpoint's settings instead.",
    });

    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));
    fireEvent.click(screen.getByText("Edit with AI"));
    fireEvent.change(screen.getByPlaceholderText(/cancels an order/i), {
      target: { value: "change the rate limit to 10" },
    });
    fireEvent.click(screen.getByText("Send"));

    expect(
      await screen.findByText("Changing the rate limit isn't a tool; use this endpoint's settings instead."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Apply changes")).not.toBeInTheDocument();
  });

  it("shows failed drafts (not hidden) during Edit with prompt", async () => {
    draftMcpEndpointTools.mockResolvedValueOnce({
      tools: [],
      tables_used: [],
      failed: [{ intent: "drop the orders table", error: "destructive statement rejected" }],
    });

    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));
    fireEvent.click(screen.getByText("Edit with AI"));
    fireEvent.change(screen.getByPlaceholderText(/cancels an order/i), {
      target: { value: "drop the orders table" },
    });
    fireEvent.click(screen.getByText("Send"));

    expect(await screen.findByText("drop the orders table")).toBeInTheDocument();
    expect(screen.getByText("destructive statement rejected")).toBeInTheDocument();
  });

  it("SPEC-018: 'Edit with AI' blocked by analysis_required offers 'Analyze now' for the endpoint's connection", async () => {
    draftMcpEndpointTools.mockRejectedValueOnce(gateError("analysis_required"));

    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));
    fireEvent.click(screen.getByText("Edit with AI"));
    fireEvent.change(screen.getByPlaceholderText(/cancels an order/i), {
      target: { value: "add a cancel tool" },
    });
    fireEvent.click(screen.getByText("Send"));

    expect(await screen.findByText(/hasn't been analyzed yet/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("Analyze now"));
    await waitFor(() => expect(analyzeConnection).toHaveBeenCalledWith("conn_1"));
    expect(await screen.findByText(/Analysis is running/)).toBeInTheDocument();
  });

  it("SPEC-018: 'Edit with AI' blocked by analysis_in_progress shows the waiting message with no action", async () => {
    draftMcpEndpointTools.mockRejectedValueOnce(gateError("analysis_in_progress"));

    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));
    fireEvent.click(screen.getByText("Edit with AI"));
    fireEvent.change(screen.getByPlaceholderText(/cancels an order/i), {
      target: { value: "add a cancel tool" },
    });
    fireEvent.click(screen.getByText("Send"));

    expect(
      await screen.findByText(/Analysis is running - this will be ready shortly/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Analyze now")).not.toBeInTheDocument();
  });

  it("copies and downloads the endpoint as JSON, with no token field", async () => {
    const createElementSpy = vi.spyOn(document, "createElement");
    const clickSpy = vi.fn();
    const createObjectURL = vi.fn(() => "blob:fake");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });

    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));

    fireEvent.click(screen.getByText("Copy tool config (JSON)"));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalled());
    const copied = JSON.parse(
      (navigator.clipboard.writeText as unknown as ReturnType<typeof vi.fn>).mock.calls[0][0],
    );
    expect(copied).toEqual({
      id: "ep_1",
      name: "Support bot",
      url: "http://localhost:8001/mcp/ep_1",
      rate_limit_per_min: 60,
      tools: detail.tools,
    });
    expect(copied.token).toBeUndefined();

    createElementSpy.mockImplementationOnce((tag: string) => {
      const el = document.createElement(tag);
      el.click = clickSpy;
      return el;
    });
    fireEvent.click(screen.getByText("Download tool config (JSON)"));
    expect(createObjectURL).toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalled();
  });

  it("sets an endpoint-level webhook via the header button", async () => {
    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));

    fireEvent.click(screen.getByText("Webhooks"));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByPlaceholderText("https://example.com/hooks/datapilot"), {
      target: { value: "https://example.com/hook" },
    });
    fireEvent.change(within(dialog).getByPlaceholderText("used to HMAC-sign each delivery"), {
      target: { value: "s3cr3t" },
    });
    fireEvent.click(within(dialog).getByText("Save"));

    await waitFor(() =>
      expect(setEndpointWebhook).toHaveBeenCalledWith("ep_1", {
        url: "https://example.com/hook",
        secret: "s3cr3t",
        body_template: null,
        enabled: true,
      }),
    );
  });

  it("sets a per-tool webhook via that tool's card button", async () => {
    renderDetail();
    await waitFor(() => expect(screen.getAllByText("get_orders").length).toBeGreaterThan(0));

    fireEvent.click(screen.getAllByText("Webhook")[0]);
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByPlaceholderText("https://example.com/hooks/datapilot"), {
      target: { value: "https://example.com/tool-hook" },
    });
    fireEvent.change(within(dialog).getByPlaceholderText("used to HMAC-sign each delivery"), {
      target: { value: "t00l" },
    });
    fireEvent.click(within(dialog).getByText("Save"));

    await waitFor(() =>
      expect(setToolWebhook).toHaveBeenCalledWith("ep_1", "get_orders", {
        url: "https://example.com/tool-hook",
        secret: "t00l",
        body_template: null,
        enabled: true,
      }),
    );
  });
});
