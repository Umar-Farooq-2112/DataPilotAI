"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { listApprovals } from "@/lib/api-client/approvals";
import { unreadCount } from "@/lib/api-client/notifications";
import { cn } from "@/src/lib/cn";
import { NAV_ITEMS } from "@/src/lib/nav";

const PENDING_APPROVALS_POLL_MS = 15_000;
const UNREAD_NOTIFICATIONS_POLL_MS = 15_000;

function usePendingApprovalsCount(): number {
  const [count, setCount] = useState(0);
  useEffect(() => {
    let cancelled = false;
    async function poll() {
      try {
        const rows = await listApprovals({ status: "pending", limit: 200 });
        if (!cancelled) setCount(rows.length);
      } catch {
        // the sidebar badge is a convenience, never worth surfacing an error for
      }
    }
    poll();
    const interval = setInterval(poll, PENDING_APPROVALS_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);
  return count;
}

function useUnreadNotificationsCount(): number {
  const [count, setCount] = useState(0);
  useEffect(() => {
    let cancelled = false;
    async function poll() {
      try {
        const n = await unreadCount();
        if (!cancelled) setCount(n);
      } catch {
        // the sidebar badge is a convenience, never worth surfacing an error for
      }
    }
    poll();
    const interval = setInterval(poll, UNREAD_NOTIFICATIONS_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);
  return count;
}

export function Sidebar() {
  const pathname = usePathname();
  const pendingApprovals = usePendingApprovalsCount();
  const unreadNotifications = useUnreadNotificationsCount();

  return (
    <nav
      aria-label="Primary"
      className="flex w-56 shrink-0 flex-col gap-1 border-r border-border bg-surface p-3"
    >
      <Link
        href="/"
        className="mb-3 px-2 py-1 text-sm font-semibold text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-md"
      >
        Datapilot AI
      </Link>
      <ul className="flex flex-col gap-0.5">
        {NAV_ITEMS.map((item) => {
          const active =
            pathname === item.href || pathname.startsWith(`${item.href}/`);
          return (
            <li key={item.href}>
              <Link
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "block rounded-md px-2 py-1.5 text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active
                    ? "bg-primary/10 text-primary"
                    : "text-muted-foreground hover:bg-surface-muted hover:text-foreground",
                )}
              >
                {item.label}
                {item.href === "/approvals" && pendingApprovals > 0 && (
                  <span className="ml-2 rounded-full bg-primary px-1.5 py-0.5 text-xs text-primary-foreground">
                    {pendingApprovals}
                  </span>
                )}
                {item.href === "/notifications" && unreadNotifications > 0 && (
                  <span className="ml-2 rounded-full bg-primary px-1.5 py-0.5 text-xs text-primary-foreground">
                    {unreadNotifications}
                  </span>
                )}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
