import { redirect } from "next/navigation";
import type { ReactNode } from "react";

import { fetchMe } from "@/src/api/server";
import { AppShell } from "@/src/components/layout/AppShell";

/**
 * The server-validated half of the auth guard (SPEC-003 R8): `middleware.ts` already rejected
 * requests with no `dp_session` cookie at all; this catches a cookie that is present but expired
 * or otherwise invalid, by actually asking the api service.
 */
export default async function AppLayout({ children }: { children: ReactNode }) {
  const me = await fetchMe();
  if (!me) {
    redirect("/login");
  }
  return <AppShell>{children}</AppShell>;
}
