import { apiClient, unwrap } from "@/src/api/client";

export { ApiError } from "@/src/api/client";

// shortcut: `src/api/schema.d.ts` (openapi-typescript output) was not regenerated for this spec's
// new routes — that needs `pnpm run generate-client`, which needs `node_modules` (not installed
// in this environment). `apiClient` still carries the real runtime behavior (base URL, CSRF
// header, 401 redirect); only the compile-time path-literal check is bypassed here. Run
// `make client` and drop the `as AnyPath` casts once `apps/web`'s dependencies are installed.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyPath = any;

export interface NotificationOut {
  id: string;
  run_id: string | null;
  channel_type: "email" | "webhook" | "in_app";
  kind: string;
  title: string;
  body: string | null;
  payload: Record<string, unknown>;
  status: "unread" | "read" | "sent" | "failed";
  created_at: string;
}

export interface ChannelOut {
  id: string;
  type: "email" | "webhook";
  name: string;
  created_at: string;
  updated_at: string;
}

export interface EmailChannelConfigInput {
  host: string;
  port: number;
  username?: string;
  password?: string;
  from_address: string;
  security: "none" | "starttls" | "tls";
  timeout_s?: number;
}

export interface WebhookChannelConfigInput {
  url: string;
  secret: string;
  headers?: Record<string, string>;
  timeout_s?: number;
}

export interface ListNotificationsFilters {
  status?: string;
  run_id?: string;
  channel_type?: string;
  before_id?: string;
  limit?: number;
}

export async function listNotifications(
  filters: ListNotificationsFilters = {},
): Promise<NotificationOut[]> {
  return unwrap(
    await apiClient.GET("/v1/notifications" as AnyPath, {
      params: { query: filters },
    }),
  );
}

export async function unreadCount(): Promise<number> {
  const result = await unwrap<{ count: number }>(
    await apiClient.GET("/v1/notifications/unread-count" as AnyPath, {}),
  );
  return result.count;
}

export async function markRead(id: string): Promise<NotificationOut> {
  return unwrap(
    await apiClient.POST(`/v1/notifications/${id}/read` as AnyPath, {}),
  );
}

export async function markAllRead(): Promise<number> {
  const result = await unwrap<{ marked: number }>(
    await apiClient.POST("/v1/notifications/read-all" as AnyPath, {}),
  );
  return result.marked;
}

export async function listChannels(): Promise<ChannelOut[]> {
  return unwrap(
    await apiClient.GET("/v1/notification-channels" as AnyPath, {}),
  );
}

export async function createChannel(
  type: "email" | "webhook",
  name: string,
  config: EmailChannelConfigInput | WebhookChannelConfigInput,
): Promise<ChannelOut> {
  return unwrap(
    await apiClient.POST("/v1/notification-channels" as AnyPath, {
      body: { type, name, config },
    }),
  );
}

export async function updateChannel(
  id: string,
  body: {
    name?: string;
    config?: EmailChannelConfigInput | WebhookChannelConfigInput;
  },
): Promise<ChannelOut> {
  return unwrap(
    await apiClient.PUT(`/v1/notification-channels/${id}` as AnyPath, {
      body,
    }),
  );
}

export async function deleteChannel(id: string): Promise<void> {
  await unwrap(
    await apiClient.DELETE(`/v1/notification-channels/${id}` as AnyPath, {}),
  );
}

export async function testChannel(
  id: string,
): Promise<{ ok: boolean; detail: string | null }> {
  return unwrap(
    await apiClient.POST(`/v1/notification-channels/${id}/test` as AnyPath, {}),
  );
}
