import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type ConnectionOut = components["schemas"]["ConnectionOut"];
export type ConnectionCreateRequest =
  components["schemas"]["ConnectionCreateRequest"];
export type ConnectionUpdateRequest =
  components["schemas"]["ConnectionUpdateRequest"];
export type ConnectionTestResponse =
  components["schemas"]["ConnectionTestResponse"];
export type CheckResultOut = components["schemas"]["CheckResultOut"];
export type SchemaSnapshotOut = components["schemas"]["SchemaSnapshotOut"];
export type QueryRequestBody = components["schemas"]["QueryRequestBody"];
export type QueryResponse = components["schemas"]["QueryResponse"];

export { ApiError } from "@/src/api/client";

export async function listConnections(): Promise<ConnectionOut[]> {
  return unwrap(await apiClient.GET("/v1/connections"));
}

export async function getConnection(id: string): Promise<ConnectionOut> {
  return unwrap(
    await apiClient.GET("/v1/connections/{connection_id}", {
      params: { path: { connection_id: id } },
    }),
  );
}

export async function createConnection(
  body: ConnectionCreateRequest,
): Promise<ConnectionOut> {
  return unwrap(await apiClient.POST("/v1/connections", { body }));
}

export async function updateConnection(
  id: string,
  body: ConnectionUpdateRequest,
): Promise<ConnectionOut> {
  return unwrap(
    await apiClient.PATCH("/v1/connections/{connection_id}", {
      params: { path: { connection_id: id } },
      body,
    }),
  );
}

export async function deleteConnection(id: string): Promise<void> {
  unwrap(
    await apiClient.DELETE("/v1/connections/{connection_id}", {
      params: { path: { connection_id: id } },
    }),
  );
}

export async function testConnection(
  id: string,
): Promise<ConnectionTestResponse> {
  return unwrap(
    await apiClient.POST("/v1/connections/{connection_id}/test", {
      params: { path: { connection_id: id } },
    }),
  );
}

export async function createSchemaSnapshot(
  id: string,
): Promise<SchemaSnapshotOut> {
  return unwrap(
    await apiClient.POST("/v1/connections/{connection_id}/schema-snapshots", {
      params: { path: { connection_id: id } },
    }),
  );
}

export async function getLatestSchemaSnapshot(
  id: string,
): Promise<SchemaSnapshotOut> {
  return unwrap(
    await apiClient.GET(
      "/v1/connections/{connection_id}/schema-snapshots/latest",
      { params: { path: { connection_id: id } } },
    ),
  );
}

export async function runQuery(
  id: string,
  body: QueryRequestBody,
): Promise<QueryResponse> {
  return unwrap(
    await apiClient.POST("/v1/connections/{connection_id}/query", {
      params: { path: { connection_id: id } },
      body,
    }),
  );
}
