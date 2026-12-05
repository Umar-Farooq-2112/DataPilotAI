"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { listApprovals } from "@/lib/api-client/approvals";
import { unreadCount } from "@/lib/api-client/notifications";
import { useLogout, useMe } from "@/src/api/hooks";
import { cn } from "@/src/lib/cn";
import { NAV_ITEMS } from "@/src/lib/nav";
import { useToast } from "@/src/components/ui/Toast";

import { ChevronDownIcon, LogoMark } from "./icons";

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

/** The bottom-of-sidebar user menu (avatar + name/email + chevron), per the reference product's
 * sidebar anatomy — this is also where sign-out now lives (moved out of the top bar). */
function UserMenu() {
  const me = useMe();
  const logout = useLogout();
  const router = useRouter();
  const { show } = useToast();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: MouseEvent) {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  async function onSignOut() {
    setOpen(false);
    try {
      await logout.mutateAsync();
    } catch {
      // Fall through: redirect to /login regardless, since the session is unusable either way.
    }
    show({ title: "Signed out" });
    router.replace("/login");
  }

  const email = me.data?.email ?? "";
  const initial = email ? email[0]!.toUpperCase() : "?";

  return (
    <div ref={ref} className="relative">
      {open ? (
        <div
          role="menu"
          className="absolute bottom-full left-0 mb-1 w-full min-w-48 rounded-lg border border-border bg-surface p-1 shadow-lg"
        >
          <button
            type="button"
            role="menuitem"
            onClick={onSignOut}
            className="block w-full rounded-md px-2.5 py-1.5 text-left text-sm text-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            Sign out
          </button>
        </div>
      ) : null}
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left transition-colors hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary/10 text-sm font-semibold text-primary">
          {initial}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-foreground">
            {email || "Account"}
          </span>
          <span className="block truncate text-xs text-muted-foreground">
            Signed in
          </span>
        </span>
        <ChevronDownIcon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      </button>
    </div>
  );
}

export function Sidebar({ collapsed = false }: { collapsed?: boolean }) {
  const pathname = usePathname();
  const pendingApprovals = usePendingApprovalsCount();
  const unreadNotifications = useUnreadNotificationsCount();

  return (
    <nav
      aria-label="Primary"
      className={cn(
        "flex shrink-0 flex-col border-r border-border bg-surface transition-[width] duration-200 ease-out",
        collapsed ? "w-0 overflow-hidden border-r-0" : "w-64",
      )}
    >
      <div className="flex min-w-64 flex-col gap-6 px-4 py-5">
        <Link
          href="/"
          className="flex items-center gap-2.5 rounded-md px-1 py-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <LogoMark />
          <span className="text-[15px] font-semibold tracking-tight text-foreground">
            Datapilot<span className="font-normal text-muted-foreground"> AI</span>
          </span>
        </Link>

        <div className="flex flex-col gap-1.5">
          <span className="px-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
            Workspace
          </span>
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
                      "flex items-center justify-between rounded-lg px-2.5 py-2 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      active
                        ? "bg-surface-muted font-medium text-foreground"
                        : "font-normal text-muted-foreground hover:bg-surface-muted/60 hover:text-foreground",
                    )}
                  >
                    <span>{item.label}</span>
                    {item.href === "/approvals" && pendingApprovals > 0 && (
                      <span className="rounded-full bg-primary px-1.5 py-0.5 text-[10px] font-semibold text-primary-foreground">
                        {pendingApprovals}
                      </span>
                    )}
                    {item.href === "/notifications" && unreadNotifications > 0 && (
                      <span className="rounded-full bg-primary px-1.5 py-0.5 text-[10px] font-semibold text-primary-foreground">
                        {unreadNotifications}
                      </span>
                    )}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      </div>

      <div className="mt-auto min-w-64 border-t border-border px-3 py-3">
        <UserMenu />
      </div>
    </nav>
  );
}
