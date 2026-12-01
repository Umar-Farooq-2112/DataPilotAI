"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import {
  listNotifications,
  markAllRead,
  markRead,
  unreadCount,
  type NotificationOut,
} from "@/lib/api-client/notifications";
import { useLogout, useMe } from "@/src/api/hooks";
import { ThemeToggle } from "@/src/components/theme";
import { useToast } from "@/src/components/ui/Toast";

const UNREAD_POLL_MS = 15_000;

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
        aria-label="Notifications"
        className="relative rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        Notifications
        {count > 0 && (
          <span className="ml-1 rounded-full bg-primary px-1.5 py-0.5 text-xs text-primary-foreground">
            {count}
          </span>
        )}
      </button>
      {open ? (
        <div
          role="menu"
          className="absolute right-0 z-10 mt-1 w-80 rounded-md border border-border bg-surface p-1 shadow-md"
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

export function TopBar() {
  const me = useMe();
  const logout = useLogout();
  const router = useRouter();
  const { show } = useToast();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    function onPointerDown(event: MouseEvent) {
      if (!menuRef.current?.contains(event.target as Node)) setMenuOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setMenuOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  async function onSignOut() {
    setMenuOpen(false);
    try {
      await logout.mutateAsync();
    } catch {
      // Fall through: redirect to /login regardless, since the session is unusable either way.
    }
    show({ title: "Signed out" });
    router.replace("/login");
  }

  return (
    <header className="flex h-14 shrink-0 items-center justify-between border-b border-border bg-surface px-4">
      <div />
      <div className="flex items-center gap-2">
        <NotificationBell />
        <ThemeToggle />
        <div ref={menuRef} className="relative">
          <button
            type="button"
            onClick={() => setMenuOpen((open) => !open)}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {me.data?.email ?? "Account"}
          </button>
          {menuOpen ? (
            <div
              role="menu"
              className="absolute right-0 mt-1 min-w-40 rounded-md border border-border bg-surface p-1 shadow-md"
            >
              <button
                type="button"
                role="menuitem"
                onClick={onSignOut}
                className="block w-full rounded-md px-2 py-1.5 text-left text-sm text-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                Sign out
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </header>
  );
}
