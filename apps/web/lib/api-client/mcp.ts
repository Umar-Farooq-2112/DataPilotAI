import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type ToolIn = components["schemas"]["ToolIn"];
export type ToolOut = components["schemas"]["ToolOut"];
export type McpEndpointOut = components["schemas"]["McpEndpointOut"];
export type McpEndpointDetailOut = components["schemas"]["McpEndpointDetailOut"];
export type McpEndpointCreateRequest =
  components["schemas"]["McpEndpointCreateRequest"];
export type McpEndpointCreateResponse =
  components["schemas"]["McpEndpointCreateResponse"];
export type McpEndpointPatchRequest =
  components["schemas"]["McpEndpointPatchRequest"];
export type McpCallOut = components["schemas"]["McpCallOut"];
export type TestCallRequest = components["schemas"]["TestCallRequest"];
export type TestCallResponse = components["schemas"]["TestCallResponse"];
export type McpDraftToolsRequest = components["schemas"]["DraftToolsRequest"];
export type McpDraftToolsResponse = components["schemas"]["DraftToolsResponse"];
export type McpDraftToolFailure = components["schemas"]["FailedDraftOut"];
export type ToolWebhookIn = components["schemas"]["ToolWebhookIn"];
export type ToolWebhookOut = components["schemas"]["ToolWebhookOut"];

export { ApiError } from "@/src/api/client";

export async function listMcpEndpoints(): Promise<McpEndpointOut[]> {
  return unwrap(await apiClient.GET("/v1/mcp-endpoints")).endpoints;
}

export async function getMcpEndpoint(
  id: string,
): Promise<McpEndpointDetailOut> {
  return unwrap(
    await apiClient.GET("/v1/mcp-endpoints/{endpoint_id}", {
      params: { path: { endpoint_id: id } },
    }),
  );
}

export async function createMcpEndpoint(
  body: McpEndpointCreateRequest,
): Promise<McpEndpointCreateResponse> {
  return unwrap(await apiClient.POST("/v1/mcp-endpoints", { body }));
}

export async function patchMcpEndpoint(
  id: string,
  body: McpEndpointPatchRequest,
): Promise<McpEndpointDetailOut> {
  return unwrap(
    await apiClient.PATCH("/v1/mcp-endpoints/{endpoint_id}", {
      params: { path: { endpoint_id: id } },
      body,
    }),
  );
}

export async function deleteMcpEndpoint(id: string): Promise<void> {
  unwrap(
    await apiClient.DELETE("/v1/mcp-endpoints/{endpoint_id}", {
      params: { path: { endpoint_id: id } },
    }),
  );
}

export async function rotateMcpEndpointToken(
  id: string,
): Promise<{ token: string }> {
  return unwrap(
    await apiClient.POST("/v1/mcp-endpoints/{endpoint_id}/rotate-token", {
      params: { path: { endpoint_id: id } },
    }),
  );
}

export async function listMcpCalls(
  id: string,
  query?: { before_id?: string; limit?: number },
): Promise<{ calls: McpCallOut[]; next_before_id: string | null }> {
  const result = unwrap(
    await apiClient.GET("/v1/mcp-endpoints/{endpoint_id}/calls", {
      params: { path: { endpoint_id: id }, query },
    }),
  );
  return { calls: result.calls, next_before_id: result.next_before_id ?? null };
}

/** SPEC-017 R1: draft candidate tools from a prompt - no side effects, nothing is created. */
export async function draftMcpEndpointTools(
  body: McpDraftToolsRequest,
): Promise<McpDraftToolsResponse> {
  return unwrap(
    await apiClient.POST("/v1/mcp-endpoints/draft-tools", { body }),
  );
}

/** SPEC-019 R2: the endpoint-level webhook, fired for every tool call on this endpoint. */
export async function setEndpointWebhook(
  id: string,
  body: ToolWebhookIn,
): Promise<McpEndpointDetailOut> {
  return unwrap(
    await apiClient.PUT("/v1/mcp-endpoints/{endpoint_id}/webhook", {
      params: { path: { endpoint_id: id } },
      body,
    }),
  );
}

export async function removeEndpointWebhook(
  id: string,
): Promise<McpEndpointDetailOut> {
  return unwrap(
    await apiClient.DELETE("/v1/mcp-endpoints/{endpoint_id}/webhook", {
      params: { path: { endpoint_id: id } },
    }),
  );
}

/** SPEC-019 R2: a webhook scoped to one tool, independent of the endpoint-level one. */
export async function setToolWebhook(
  id: string,
  toolName: string,
  body: ToolWebhookIn,
): Promise<McpEndpointDetailOut> {
  return unwrap(
    await apiClient.PUT("/v1/mcp-endpoints/{endpoint_id}/tools/{tool_name}/webhook", {
      params: { path: { endpoint_id: id, tool_name: toolName } },
      body,
    }),
  );
}

export async function removeToolWebhook(
  id: string,
  toolName: string,
): Promise<McpEndpointDetailOut> {
  return unwrap(
    await apiClient.DELETE("/v1/mcp-endpoints/{endpoint_id}/tools/{tool_name}/webhook", {
      params: { path: { endpoint_id: id, tool_name: toolName } },
    }),
  );
}

export async function testCallMcpEndpoint(
  id: string,
  body: TestCallRequest,
): Promise<TestCallResponse> {
  return unwrap(
    await apiClient.POST("/v1/mcp-endpoints/{endpoint_id}/test-call", {
      params: { path: { endpoint_id: id } },
      body,
    }),
  );
}
