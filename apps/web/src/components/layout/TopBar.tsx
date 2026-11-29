"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { useLogout, useMe } from "@/src/api/hooks";
import { ThemeToggle } from "@/src/components/theme";
import { useToast } from "@/src/components/ui/Toast";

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
