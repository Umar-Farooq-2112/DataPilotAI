/**
 * Shared TanStack Query hooks for the sidebar's "pending approvals" / "unread notifications"
 * badges. Pages that change these counts (approve/reject, mark read) invalidate these same query
 * keys so the sidebar updates immediately instead of waiting out its poll interval.
 */

import { useQuery, type UseQueryResult } from "@tanstack/react-query";

import { listApprovals } from "@/lib/api-client/approvals";
import { unreadCount } from "@/lib/api-client/notifications";

const POLL_MS = 15_000;

export const PENDING_APPROVALS_QUERY_KEY = ["approvals", "pending-count"] as const;
export const UNREAD_NOTIFICATIONS_QUERY_KEY = ["notifications", "unread-count"] as const;

export function usePendingApprovalsCount(): UseQueryResult<number> {
  return useQuery({
    queryKey: PENDING_APPROVALS_QUERY_KEY,
    queryFn: async () => (await listApprovals({ status: "pending", limit: 200 })).length,
    refetchInterval: POLL_MS,
  });
}

export function useUnreadNotificationsCount(): UseQueryResult<number> {
  return useQuery({
    queryKey: UNREAD_NOTIFICATIONS_QUERY_KEY,
    queryFn: () => unreadCount(),
    refetchInterval: POLL_MS,
  });
}
