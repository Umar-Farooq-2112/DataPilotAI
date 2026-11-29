import type { components } from "./schema";

export type ConnectionOut = components["schemas"]["ConnectionOut"];
export type ConnectionCreateRequest =
  components["schemas"]["ConnectionCreateRequest"];
export type ConnectionTestResponse =
  components["schemas"]["ConnectionTestResponse"];
export type CheckResultOut = components["schemas"]["CheckResultOut"];
export type SchemaSnapshotOut = components["schemas"]["SchemaSnapshotOut"];
export type QueryRequestBody = components["schemas"]["QueryRequestBody"];
export type QueryResponse = components["schemas"]["QueryResponse"];

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

/** The error envelope every non-2xx response carries (`docs/api/README.md`). */
export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details: { field: string; issue: string }[];
    request_id: string;
  };
}

export class ApiError extends Error {
  code: string;
  details: { field: string; issue: string }[];

  constructor(body: ApiErrorBody) {
    super(body.error.message);
    this.code = body.error.code;
    this.details = body.error.details;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
    cache: "no-store",
  });
  if (!response.ok) {
    let body: ApiErrorBody | null = null;
    try {
      body = (await response.json()) as ApiErrorBody;
    } catch {
      // the body wasn't JSON (or was FastAPI's raw validation error shape); fall through
    }
    if (body?.error) {
      throw new ApiError(body);
    }
    throw new Error(`request to ${path} failed with status ${response.status}`);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export function listConnections(): Promise<ConnectionOut[]> {
  return request<ConnectionOut[]>("/v1/connections");
}

export function getConnection(id: string): Promise<ConnectionOut> {
  return request<ConnectionOut>(`/v1/connections/${id}`);
}

export function createConnection(
  body: ConnectionCreateRequest,
): Promise<ConnectionOut> {
  return request<ConnectionOut>("/v1/connections", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function deleteConnection(id: string): Promise<void> {
  return request<void>(`/v1/connections/${id}`, { method: "DELETE" });
}

export function testConnection(id: string): Promise<ConnectionTestResponse> {
  return request<ConnectionTestResponse>(`/v1/connections/${id}/test`, {
    method: "POST",
  });
}

export function createSchemaSnapshot(id: string): Promise<SchemaSnapshotOut> {
  return request<SchemaSnapshotOut>(`/v1/connections/${id}/schema-snapshots`, {
    method: "POST",
  });
}

export function getLatestSchemaSnapshot(
  id: string,
): Promise<SchemaSnapshotOut> {
  return request<SchemaSnapshotOut>(
    `/v1/connections/${id}/schema-snapshots/latest`,
  );
}

export function runQuery(
  id: string,
  body: QueryRequestBody,
): Promise<QueryResponse> {
  return request<QueryResponse>(`/v1/connections/${id}/query`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}
