import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type ProviderOut = components["schemas"]["ProviderOut"];
export type ProviderIn = components["schemas"]["ProviderIn"];
export type HealthOut = components["schemas"]["HealthOut"];
export type RouteEntry = components["schemas"]["RouteEntry"];
/** `{tier: [RouteEntry, ...]}`; the API has no named schema for this (an inline additional-
 * properties object), so it's declared here instead of imported from `components["schemas"]`. */
export type RoutesBody = Record<string, RouteEntry[]>;
export type PriceOut = components["schemas"]["PriceOut"];
export type PriceIn = components["schemas"]["PriceIn"];
export type TestRequest = components["schemas"]["TestRequest"];
export type TestResponse = components["schemas"]["TestResponse"];

export { ApiError } from "@/src/api/client";

export const llm = {
  async listProviders(): Promise<ProviderOut[]> {
    return unwrap(await apiClient.GET("/v1/llm/providers"));
  },

  async putProvider(name: string, body: ProviderIn): Promise<ProviderOut> {
    return unwrap(
      await apiClient.PUT("/v1/llm/providers/{name}", {
        params: { path: { name } },
        body,
      }),
    );
  },

  async deleteProvider(name: string): Promise<void> {
    unwrap(
      await apiClient.DELETE("/v1/llm/providers/{name}", {
        params: { path: { name } },
      }),
    );
  },

  async checkHealth(name: string): Promise<HealthOut> {
    return unwrap(
      await apiClient.POST("/v1/llm/providers/{name}/health", {
        params: { path: { name } },
      }),
    );
  },

  async getRoutes(): Promise<RoutesBody> {
    return unwrap(await apiClient.GET("/v1/llm/routes"));
  },

  async putRoutes(body: RoutesBody): Promise<RoutesBody> {
    return unwrap(await apiClient.PUT("/v1/llm/routes", { body }));
  },

  async listPrices(): Promise<PriceOut[]> {
    return unwrap(await apiClient.GET("/v1/llm/prices"));
  },

  async putPrices(body: PriceIn[]): Promise<PriceOut[]> {
    return unwrap(await apiClient.PUT("/v1/llm/prices", { body }));
  },

  async test(body: TestRequest): Promise<TestResponse> {
    return unwrap(await apiClient.POST("/v1/llm/test", { body }));
  },
};
