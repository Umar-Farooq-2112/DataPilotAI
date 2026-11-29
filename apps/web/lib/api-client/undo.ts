import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type UndoPlanOut = components["schemas"]["UndoPlanOut"];
export type UndoResultOut = components["schemas"]["UndoResultOut"];

export { ApiError } from "@/src/api/client";

export async function getUndoPlan(stepId: string): Promise<UndoPlanOut> {
  return unwrap(
    await apiClient.GET("/v1/steps/{step_id}/undo", {
      params: { path: { step_id: stepId } },
    }),
  );
}

export async function undoStep(stepId: string): Promise<UndoResultOut> {
  return unwrap(
    await apiClient.POST("/v1/steps/{step_id}/undo", {
      params: { path: { step_id: stepId } },
      body: { confirm: true },
    }),
  );
}
