/**
 * The CSRF token lives in memory only (never localStorage/cookies): SPEC-003 R6/R7. It is set from
 * the login response and refreshed from `GET /v1/auth/me` on app load, since the token itself is
 * only ever sent back by the server in those two responses' bodies.
 */

let csrfToken: string | null = null;

export function getCsrfToken(): string | null {
  return csrfToken;
}

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}
