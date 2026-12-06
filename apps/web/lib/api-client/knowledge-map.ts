import { apiClient, unwrap } from "@/src/api/client";
import type { components } from "@/src/api/schema";

export type KnowledgeMapSummaryOut =
  components["schemas"]["KnowledgeMapSummaryOut"];
export type KnowledgeItemOut = components["schemas"]["KnowledgeItemOut"];

export { ApiError } from "@/src/api/client";

export async function getKnowledgeMapSummary(
  connectionId: string,
): Promise<KnowledgeMapSummaryOut> {
  return unwrap(
    await apiClient.GET("/v1/connections/{connection_id}/knowledge-map", {
      params: { path: { connection_id: connectionId } },
    }),
  );
}

/** Fetches every knowledge item of `kind` for a connection (paginates through `next_cursor`;
 * knowledge maps are small enough that a diagram needs the whole set at once). */
export async function listAllKnowledgeItems(
  connectionId: string,
  kind: string,
): Promise<KnowledgeItemOut[]> {
  const items: KnowledgeItemOut[] = [];
  let cursor: string | null = null;
  do {
    const page: { items: KnowledgeItemOut[]; next_cursor: string | null } = await unwrap(
      await apiClient.GET("/v1/knowledge-items", {
        params: {
          query: {
            connection_id: connectionId,
            kind,
            limit: 200,
            cursor: cursor ?? undefined,
          },
        },
      }),
    );
    items.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor);
  return items;
}

/** Starts an analysis run for a connection (`POST /v1/connections/{id}/analyze`, 202). */
export async function analyzeConnection(connectionId: string): Promise<{ run_id: string }> {
  return unwrap(
    await apiClient.POST("/v1/connections/{connection_id}/analyze", {
      params: { path: { connection_id: connectionId } },
      body: {},
    }),
  );
}
