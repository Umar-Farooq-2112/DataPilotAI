"use client";

import type { ReactNode } from "react";

/**
 * SPEC-016 R13: the app is light-only now — dark/system theming, the `dp-theme` localStorage
 * toggle and `<ThemeToggle>` are removed entirely. This file is kept only as a thin, no-op-safe
 * wrapper so `apps/web/src/components/providers.tsx`'s provider tree doesn't need to change and
 * any future code importing `ThemeProvider` keeps working; it renders its children unchanged.
 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  return <>{children}</>;
}
