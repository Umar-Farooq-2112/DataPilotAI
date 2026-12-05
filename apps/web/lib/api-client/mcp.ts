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
