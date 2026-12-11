import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type ProjectOut = components["schemas"]["ProjectOut"];

export async function listProjects(): Promise<ProjectOut[]> {
  return unwrap(await apiClient.GET("/v1/projects"));
}
