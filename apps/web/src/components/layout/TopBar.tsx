"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import {
  listNotifications,
  markAllRead,
  markRead,
  unreadCount,
  type NotificationOut,
} from "@/lib/api-client/notifications";
import { NAV_ITEMS } from "@/src/lib/nav";

import { BellIcon, SidebarCollapseIcon } from "./icons";

const UNREAD_POLL_MS = 15_000;

function useBreadcrumb(): string {
  const pathname = usePathname();
  if (pathname === "/") return "Dashboard";
  const item = NAV_ITEMS.find(
    (n) => pathname === n.href || pathname.startsWith(`${n.href}/`),
  );
  return item?.label ?? "Datapilot AI";
}

function NotificationBell() {
  const [count, setCount] = useState(0);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotificationOut[] | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    async function poll() {
      try {
        const n = await unreadCount();
        if (!cancelled) setCount(n);
      } catch {
        // the bell badge is a convenience, never worth surfacing an error for
      }
    }
    poll();
    const interval = setInterval(poll, UNREAD_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    listNotifications({ status: "unread", limit: 10 })
      .then((rows) => {
        if (!cancelled) setItems(rows);
      })
      .catch(() => {
        if (!cancelled) setItems([]);
      });
    function onPointerDown(event: MouseEvent) {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => {
      cancelled = true;
      document.removeEventListener("mousedown", onPointerDown);
    };
  }, [open]);

  async function onMarkRead(id: string) {
    try {
      await markRead(id);
      setItems((prev) => prev?.filter((n) => n.id !== id) ?? null);
      setCount((c) => Math.max(0, c - 1));
    } catch {
      // best effort; the list/badge will catch up on the next poll
    }
  }

  async function onMarkAllRead() {
    try {
      await markAllRead();
      setItems([]);
      setCount(0);
    } catch {
      // best effort; the list/badge will catch up on the next poll
    }
  }

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={count > 0 ? `Notifications, ${count} unread` : "Notifications"}
        className="relative flex h-9 w-9 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <BellIcon className="h-[18px] w-[18px]" />
        {count > 0 && (
          <span
            aria-hidden="true"
            className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-danger"
          />
        )}
      </button>
      {open ? (
        <div
          role="menu"
          className="absolute right-0 z-10 mt-2 w-80 rounded-xl border border-border bg-surface p-1 shadow-lg"
        >
          {items === null ? (
            <p className="px-2 py-2 text-sm text-muted-foreground">Loading…</p>
          ) : items.length === 0 ? (
            <p className="px-2 py-2 text-sm text-muted-foreground">
              No unread notifications.
            </p>
          ) : (
            <ul className="flex max-h-80 flex-col gap-0.5 overflow-y-auto">
              {items.map((n) => (
                <li key={n.id}>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => onMarkRead(n.id)}
                    className="block w-full rounded-md px-2 py-1.5 text-left text-sm text-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <span className="block font-medium">{n.title}</span>
                    {n.body && (
                      <span className="block truncate text-xs text-muted-foreground">
                        {n.body}
                      </span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="mt-1 flex items-center justify-between border-t border-border pt-1">
            <button
              type="button"
              onClick={onMarkAllRead}
              className="rounded-md px-2 py-1 text-xs text-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              Mark all read
            </button>
            <Link
              href="/notifications"
              onClick={() => setOpen(false)}
              className="rounded-md px-2 py-1 text-xs text-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              View all
            </Link>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function TopBar({
  onToggleSidebar,
}: {
  onToggleSidebar?: () => void;
}) {
  const breadcrumb = useBreadcrumb();

  return (
    <header className="flex h-14 shrink-0 items-center justify-between bg-background px-6">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onToggleSidebar}
          aria-label="Toggle sidebar"
          className="flex h-8 w-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <SidebarCollapseIcon />
        </button>
        <span className="text-sm font-medium text-muted-foreground">
          {breadcrumb}
        </span>
      </div>
      <div className="flex items-center gap-1">
        <NotificationBell />
      </div>
    </header>
  );
}
