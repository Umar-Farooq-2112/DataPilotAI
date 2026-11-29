import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type AgentOut = components["schemas"]["AgentOut"];
export type AgentCreateRequest = components["schemas"]["AgentCreateRequest"];
export type WorkflowOut = components["schemas"]["WorkflowOut"];
export type WorkflowUpdateRequest =
  components["schemas"]["WorkflowUpdateRequest"];
export type RunRequest = components["schemas"]["RunRequest"];
export type RunStartedOut = components["schemas"]["RunStartedOut"];
export type ValidateResponse = components["schemas"]["ValidateResponse"];

export { ApiError } from "@/src/api/client";

export async function listAgents(): Promise<AgentOut[]> {
  return unwrap(await apiClient.GET("/v1/agents"));
}

export async function getAgent(id: string): Promise<AgentOut> {
  return unwrap(
    await apiClient.GET("/v1/agents/{agent_id}", {
      params: { path: { agent_id: id } },
    }),
  );
}

export async function createAgent(body: AgentCreateRequest): Promise<AgentOut> {
  return unwrap(await apiClient.POST("/v1/agents", { body }));
}

export async function updateAgentWorkflow(
  id: string,
  body: WorkflowUpdateRequest,
): Promise<WorkflowOut> {
  return unwrap(
    await apiClient.PUT("/v1/agents/{agent_id}/workflow", {
      params: { path: { agent_id: id } },
      body,
    }),
  );
}

export async function publishAgent(id: string): Promise<AgentOut> {
  return unwrap(
    await apiClient.POST("/v1/agents/{agent_id}/publish", {
      params: { path: { agent_id: id } },
    }),
  );
}

export async function pauseAgent(id: string): Promise<AgentOut> {
  return unwrap(
    await apiClient.POST("/v1/agents/{agent_id}/pause", {
      params: { path: { agent_id: id } },
    }),
  );
}

export async function resumeAgent(id: string): Promise<AgentOut> {
  return unwrap(
    await apiClient.POST("/v1/agents/{agent_id}/resume", {
      params: { path: { agent_id: id } },
    }),
  );
}

export async function runAgent(
  id: string,
  body: RunRequest,
): Promise<RunStartedOut> {
  return unwrap(
    await apiClient.POST("/v1/agents/{agent_id}/run", {
      params: { path: { agent_id: id } },
      body,
    }),
  );
}

export async function listAgentVersions(id: string): Promise<WorkflowOut[]> {
  return unwrap(
    await apiClient.GET("/v1/agents/{agent_id}/versions", {
      params: { path: { agent_id: id } },
    }),
  );
}

export async function validateWorkflow(
  definition: Record<string, unknown>,
): Promise<ValidateResponse> {
  return unwrap(
    await apiClient.POST("/v1/workflows/validate", {
      body: { definition },
    }),
  );
}
