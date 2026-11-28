import type { components } from "./schema";

export type ReadyResponse = components["schemas"]["ReadyResponse"];

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export async function getReadiness(): Promise<ReadyResponse> {
  const response = await fetch(`${API_BASE_URL}/readyz`, { cache: "no-store" });
  return (await response.json()) as ReadyResponse;
}
