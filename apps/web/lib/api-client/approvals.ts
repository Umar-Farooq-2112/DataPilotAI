import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type ApprovalOut = components["schemas"]["ApprovalOut"];

export { ApiError } from "@/src/api/client";

export interface ListApprovalsFilters {
  status?: string;
  run_id?: string;
  limit?: number;
}

export async function listApprovals(
  filters: ListApprovalsFilters = {},
): Promise<ApprovalOut[]> {
  return unwrap(
    await apiClient.GET("/v1/approvals", {
      params: { query: filters },
    }),
  );
}

export async function getApproval(id: string): Promise<ApprovalOut> {
  return unwrap(
    await apiClient.GET("/v1/approvals/{approval_id}", {
      params: { path: { approval_id: id } },
    }),
  );
}

export async function decideApproval(
  id: string,
  decision: "approve" | "reject",
  reason?: string,
): Promise<ApprovalOut> {
  return unwrap(
    await apiClient.POST("/v1/approvals/{approval_id}/decide", {
      params: { path: { approval_id: id } },
      body: { decision, reason },
    }),
  );
}
