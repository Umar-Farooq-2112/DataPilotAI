/**
 * Server-only helper for Server Components (SPEC-003 R8): validates the incoming request's
 * session by calling `GET /v1/auth/me` on the api service directly, forwarding the browser's
 * cookies by hand (a plain `fetch`, not the generated client, since the client's
 * `credentials: "include"` has no effect on the server — there is no browser cookie jar there).
 */
import { cookies } from "next/headers";

export interface ServerMeResult {
  id: string;
  email: string;
  role: string;
  tenant_id: string;
}

/** Fails closed: an unreachable api service is treated the same as "not signed in", never as a
 * crashed page (so a down backend sends the user to /login, not a 500). */
export async function fetchMe(): Promise<ServerMeResult | null> {
  const cookieStore = await cookies();
  const cookieHeader = cookieStore.toString();
  if (!cookieHeader) return null;

  const baseUrl = process.env.API_INTERNAL_URL ?? "http://api:8000";
  try {
    const response = await fetch(`${baseUrl}/v1/auth/me`, {
      headers: { cookie: cookieHeader },
      cache: "no-store",
    });
    if (!response.ok) return null;
    return (await response.json()) as ServerMeResult;
  } catch {
    return null;
  }
}
