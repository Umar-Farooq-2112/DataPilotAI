import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type SuggestionOut = components["schemas"]["SuggestionOut"];
export type BuildOut = components["schemas"]["BuildOut"];
export type RunStartedOut = components["schemas"]["RunStartedOut"];

export { ApiError } from "@/src/api/client";

export async function listSuggestions(params?: {
  connection_id?: string;
  kind?: string;
  status?: string;
}): Promise<SuggestionOut[]> {
  return unwrap(
    await apiClient.GET("/v1/suggestions", { params: { query: params } }),
  );
}

export async function getSuggestion(id: string): Promise<SuggestionOut> {
  return unwrap(
    await apiClient.GET("/v1/suggestions/{suggestion_id}", {
      params: { path: { suggestion_id: id } },
    }),
  );
}

export async function refreshSuggestions(
  connection_id: string,
): Promise<RunStartedOut> {
  return unwrap(
    await apiClient.POST("/v1/suggestions/refresh", {
      body: { connection_id },
    }),
  );
}

export async function dismissSuggestion(id: string): Promise<SuggestionOut> {
  return unwrap(
    await apiClient.POST("/v1/suggestions/{suggestion_id}/dismiss", {
      params: { path: { suggestion_id: id } },
    }),
  );
}

export async function buildSuggestion(
  id: string,
  name?: string,
): Promise<BuildOut> {
  return unwrap(
    await apiClient.POST("/v1/suggestions/{suggestion_id}/build", {
      params: { path: { suggestion_id: id } },
      body: { name },
    }),
  );
}

export async function generateAgent(body: {
  connection_id: string;
  request: string;
  name?: string;
}): Promise<RunStartedOut> {
  return unwrap(await apiClient.POST("/v1/agents/generate", { body }));
}
