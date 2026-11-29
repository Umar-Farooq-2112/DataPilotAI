import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/**
 * Auth guard (SPEC-003 R8): a fast, cookie-presence-only check that runs before any protected page
 * renders. It cannot validate the session itself (that needs Redis, reachable only from the api
 * service) — an expired-but-present cookie is instead caught by the `GET /v1/auth/me` call in the
 * `(app)` route group's layout, which redirects to plain `/login` if the session turns out invalid.
 */
const SESSION_COOKIE_NAME = "dp_session";
const PUBLIC_PATHS = ["/login"];

export function proxy(request: NextRequest): NextResponse {
  const { pathname, search } = request.nextUrl;
  const isPublic = PUBLIC_PATHS.some(
    (path) => pathname === path || pathname.startsWith(`${path}/`),
  );
  if (isPublic) {
    return NextResponse.next();
  }

  const hasSession = request.cookies.has(SESSION_COOKIE_NAME);
  if (!hasSession) {
    const loginUrl = new URL("/login", request.url);
    loginUrl.searchParams.set("next", pathname + search);
    return NextResponse.redirect(loginUrl);
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/|api/|favicon.ico).*)"],
};
