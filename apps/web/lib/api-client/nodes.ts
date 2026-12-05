import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type NodeCatalogEntry = components["schemas"]["NodeCatalogEntry"];

export async function listNodes(): Promise<NodeCatalogEntry[]> {
  return unwrap(await apiClient.GET("/v1/nodes"));
}
