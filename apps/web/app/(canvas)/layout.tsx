import { redirect } from "next/navigation";
import type { ReactNode } from "react";

import { fetchMe } from "@/src/api/server";

/**
 * SPEC-016 R12: the full-page canvas route's own layout, a sibling of `(app)` so it never gets
 * `AppShell`'s sidebar/top-bar chrome. Re-runs the same server-side auth guard as
 * `(app)/layout.tsx` (there is no `middleware.ts` enforcing this elsewhere), since the canvas
 * route still needs the session to be valid.
 */
export default async function CanvasLayout({ children }: { children: ReactNode }) {
  const me = await fetchMe();
  if (!me) {
    redirect("/login");
  }
  return <>{children}</>;
}
