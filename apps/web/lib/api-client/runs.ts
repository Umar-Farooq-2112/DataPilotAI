import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type RunOut = components["schemas"]["RunOut"];
export type RunDetailOut = components["schemas"]["RunDetailOut"];
export type StepOut = components["schemas"]["StepOut"];
export type StepAttemptOut = components["schemas"]["StepAttemptOut"];
export type PayloadOut = components["schemas"]["PayloadOut"];

export { ApiError } from "@/src/api/client";

export interface ListRunsFilters {
  agent_id?: string;
  status?: string;
  mode?: string;
  kind?: string;
  limit?: number;
}

export async function listRuns(
  filters: ListRunsFilters = {},
): Promise<RunOut[]> {
  return unwrap(
    await apiClient.GET("/v1/runs", {
      params: { query: filters },
    }),
  );
}

export async function getRun(id: string): Promise<RunDetailOut> {
  return unwrap(
    await apiClient.GET("/v1/runs/{run_id}", {
      params: { path: { run_id: id } },
    }),
  );
}

export async function cancelRun(id: string): Promise<RunOut> {
  return unwrap(
    await apiClient.POST("/v1/runs/{run_id}/cancel", {
      params: { path: { run_id: id } },
    }),
  );
}

export async function getStepPayload(
  stepId: string,
  kind: "input" | "output",
): Promise<PayloadOut> {
  return unwrap(
    await apiClient.GET("/v1/steps/{step_id}/payload/{kind}", {
      params: { path: { step_id: stepId, kind } },
    }),
  );
}
