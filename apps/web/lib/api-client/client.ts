import type { components } from "./schema";

export type ReadyResponse = components["schemas"]["ReadyResponse"];
export type ProviderOut = components["schemas"]["ProviderOut"];
export type ProviderIn = components["schemas"]["ProviderIn"];
export type RouteEntry = components["schemas"]["RouteEntry"];
export type RoutesBody = Record<string, RouteEntry[]>;
export type PriceOut = components["schemas"]["PriceOut"];
export type PriceIn = components["schemas"]["PriceIn"];
export type TestRequest = components["schemas"]["TestRequest"];
export type TestResponse = components["schemas"]["TestResponse"];
export type HealthOut = components["schemas"]["HealthOut"];

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export async function getReadiness(): Promise<ReadyResponse> {
  const response = await fetch(`${API_BASE_URL}/readyz`, { cache: "no-store" });
  return (await response.json()) as ReadyResponse;
}

class ApiError extends Error {
  constructor(
    public status: number,
    public body: unknown,
  ) {
    super(`request failed with status ${status}`);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  const body = await response.json();
  if (!response.ok) {
    throw new ApiError(response.status, body);
  }
  return body as T;
}

// SPEC-004 R8: Settings -> Models. Hand-written, typed from the generated schema, following the
// same minimal pattern as getReadiness() above - apps/web has no shared API-client layer, shared
// components or auth guard yet (SPEC-003, built in parallel, had not landed when this was built).
export const llm = {
  listProviders: () => request<ProviderOut[]>("/v1/llm/providers"),
  putProvider: (name: string, body: ProviderIn) =>
    request<ProviderOut>(`/v1/llm/providers/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  checkHealth: (name: string) =>
    request<HealthOut>(`/v1/llm/providers/${encodeURIComponent(name)}/health`, {
      method: "POST",
    }),
  getRoutes: () => request<RoutesBody>("/v1/llm/routes"),
  putRoutes: (body: RoutesBody) =>
    request<RoutesBody>("/v1/llm/routes", {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  listPrices: () => request<PriceOut[]>("/v1/llm/prices"),
  putPrices: (body: PriceIn[]) =>
    request<PriceOut[]>("/v1/llm/prices", {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  test: (body: TestRequest) =>
    request<TestResponse>("/v1/llm/test", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};

export { ApiError };
