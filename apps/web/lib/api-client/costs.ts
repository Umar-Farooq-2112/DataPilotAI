import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export { ApiError } from "@/src/api/client";

export type GroupBy = "agent" | "run" | "model" | "provider" | "day" | "purpose";
export type CostGroup = components["schemas"]["CostGroup"];
export type CostsOut = components["schemas"]["CostsOut"];
export type SummaryOut = components["schemas"]["SummaryOut"];
export type RunCostOut = components["schemas"]["RunCostOut"];
export type StepCostOut = components["schemas"]["StepCostOut"];
export type CallOut = components["schemas"]["CallOut"];
export type BudgetOut = components["schemas"]["BudgetOut"];
export type BudgetIn = components["schemas"]["BudgetIn"];
export type PriceCoverageWarning = components["schemas"]["PriceCoverageWarning"];
export type SystemStatusOut = components["schemas"]["SystemStatusOut"];

// `BudgetOut` (the API response) is the dashboard's "budget status" shape (includes spend_usd);
// kept as a separate alias so costs/page.tsx reads the same way it would once the API/doc both
// use one name throughout.
export type BudgetStatusOut = BudgetOut;

export interface ListCostsFilters {
  group_by?: GroupBy;
  from?: string;
  to?: string;
  agent_id?: string;
  run_id?: string;
  mode?: string;
}

export async function getCosts(filters: ListCostsFilters = {}): Promise<CostsOut> {
  return unwrap(
    await apiClient.GET("/v1/costs", {
      params: { query: filters },
    }),
  );
}

export async function getCostsSummary(): Promise<SummaryOut> {
  return unwrap(await apiClient.GET("/v1/costs/summary", {}));
}

export async function getRunCost(runId: string): Promise<RunCostOut> {
  return unwrap(
    await apiClient.GET("/v1/costs/runs/{run_id}", {
      params: { path: { run_id: runId } },
    }),
  );
}

export async function listBudgets(): Promise<BudgetOut[]> {
  return unwrap(await apiClient.GET("/v1/budgets", {}));
}

export async function upsertBudget(data: BudgetIn): Promise<BudgetOut> {
  return unwrap(await apiClient.PUT("/v1/budgets", { body: data }));
}

export async function deleteBudget(id: string): Promise<void> {
  await unwrap(
    await apiClient.DELETE("/v1/budgets/{budget_id}", {
      params: { path: { budget_id: id } },
    }),
  );
}

export async function getSystemStatus(): Promise<SystemStatusOut> {
  return unwrap(await apiClient.GET("/v1/system/status", {}));
}
