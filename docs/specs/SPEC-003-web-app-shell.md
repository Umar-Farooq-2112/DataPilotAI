---
status: implemented
owner: apps/web
last_reviewed: 2026-11-29
purpose: Single-admin authentication and the web app shell (navigation, shared components, generated API client).
---
# SPEC-003: Web app shell and authentication

**Status:** implemented
**Depends on:** SPEC-001 (implemented), SPEC-002 (implemented; needs `tenants`, `projects`, `users`, tenancy helpers)
**Modules touched:** `apps/api` (auth routes, middleware), `core/common` (auth helpers), `apps/web`, `tools/docs_check`

## Goal
A signed-in user lands in a polished, accessible app shell with navigation to every v1 area, shared UI
components and a typed API client, so later specs only add pages. Authentication is a single admin
account with secure server-side sessions.

## Behavior
An operator runs `make create-admin` once. In the browser they open the app, are sent to `/login`, sign in,
and see the shell: a sidebar (Connections, Knowledge map, Agents, Runs, Approvals, Notifications, Costs,
Settings), a top bar with a user menu and theme toggle, and a dashboard showing system status. Each nav item
opens a placeholder page naming the spec that will fill it. Signing out ends the session.

## Requirements

**R1 Admin creation.** `make create-admin` runs `python -m apps.api.cli create_admin`, reading `ADMIN_EMAIL`
and `ADMIN_PASSWORD` from the environment (or prompting). It creates exactly one `users` row (`role='admin'`)
in the default tenant (run `ensure_defaults()` first). If an admin exists it refuses unless
`--reset-password` is passed. Passwords are hashed with **argon2id** (new dependency allowed: `argon2-cffi`);
minimum length 12; the hash is never logged. Add `ADMIN_EMAIL` and `ADMIN_PASSWORD` to `.env.example`
(placeholders only) and a startup warning if the admin password is a known placeholder in `APP_ENV=prod`.

**R2 Sessions (server-side, Redis).**
- On login the API creates a random 32-byte session id and a random CSRF token; Redis stores
  `session:<sha256(session_id)>` → `{user_id, tenant_id, csrf, created_at}` with a sliding TTL
  (`SESSION_TTL_HOURS`, default 12) and an absolute maximum of 7 days.
- Cookie `dp_session` carries the raw session id: `HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` when
  `APP_ENV=prod` (setting `COOKIE_SECURE` overrides). The CSRF token is returned in the login response body.
- Logout deletes the Redis key and clears the cookie.

**R3 Auth endpoints.**
- `POST /v1/auth/login` `{email, password}` → `200 {user:{id,email,role,tenant_id}, csrf_token}`. Wrong
  password and unknown email both return `401 invalid_credentials` with an identical body; for unknown
  emails the server still performs a dummy hash verification so timing does not reveal which emails exist.
- `POST /v1/auth/logout` → `204`.
- `GET /v1/auth/me` → `200 {id,email,role,tenant_id}` or `401 unauthenticated`.
- Login rate limit in Redis: after `LOGIN_MAX_ATTEMPTS` (default 5) failures for the same email+IP within
  15 minutes, return `429 rate_limited` with `Retry-After`. A successful login clears the counter.

**R4 Protection and CSRF.**
- A FastAPI dependency `require_admin` guards every `/v1` route except `POST /v1/auth/login` and
  `GET /v1/system/info`. Health routes stay public. Later specs reuse the dependency.
- CSRF: every `POST`, `PUT`, `PATCH` and `DELETE` (except login) must send `X-CSRF-Token` equal to the
  session's token; otherwise `403 csrf_failed`. `GET` is exempt.
- On each authenticated request, middleware sets `current_tenant_id` (SPEC-002) from the session and clears
  it afterwards; the user id is available in the request context and added to log lines.
- Add error codes `invalid_credentials` (401), `csrf_failed` (403) to `docs/api/README.md`.

**R5 Same-origin proxy.** `apps/web/next.config.ts` rewrites `/api/:path*` to `${API_INTERNAL_URL}/:path*`
so the browser talks only to the web origin (no CORS, cookies stay first-party). `API_INTERNAL_URL` is
`http://api:8000` in Compose. The API sets no CORS headers.

**R6 Generated API client.** `make client` regenerates a typed client from `docs/api/openapi.yaml` into
`apps/web/src/api/` using `openapi-typescript` and `openapi-fetch` (new web dependencies allowed). A thin
wrapper adds `credentials: "include"`, the CSRF header (kept in memory and restored from
`GET /v1/auth/me`, see R7), parses the error envelope into a typed `ApiError`, and on `401` clears client
state and redirects to `/login?next=<path>`. TanStack Query hooks wrap the client (`useMe`, plus a pattern
documented for later specs). CI regenerates the client and fails if it differs from the committed one.

**R7 CSRF on reload.** Because the CSRF token is only returned at login, `GET /v1/auth/me` also returns
`csrf_token` for an existing valid session. The client calls it on app load and keeps the token in memory
(never in localStorage).

**R8 App shell (Next.js App Router, TypeScript strict, Tailwind).**
- Routes: `/login`, `/` (dashboard), and placeholder routes `/connections`, `/knowledge-map`, `/agents`,
  `/runs`, `/approvals`, `/notifications`, `/costs`, `/settings`. Each placeholder uses `PageHeader` and an
  `EmptyState` stating "Coming in SPEC-0NN" with the correct number.
- Auth guard in Next middleware: if the `dp_session` cookie is absent, redirect to `/login?next=<path>`;
  the server-validated check happens through `GET /v1/auth/me` in the root layout (invalid cookie → login).
- Layout: collapsible sidebar, top bar (user menu with sign out, theme toggle), content area with a
  maximum width, desktop-first and usable down to 1024 px width.
- Dashboard: system status card from `/readyz` (reuse SPEC-001's logic) and a "Get started" checklist
  card (static for now: connect a database, review the knowledge map, build an agent).
- Global `error.tsx` and `not-found.tsx`, route-level `loading.tsx` skeletons, a toast system.
- Theme: light and dark via CSS variables, follows the system setting by default, toggle stored in
  `localStorage`.

**R9 Shared components (`apps/web/src/components/ui/`).** `Button`, `Input`, `PasswordInput`, `Select`,
`Textarea`, `Card`, `Table` (with empty and loading states), `Badge`, `StatusDot`, `Tabs`, `Dialog`,
`ConfirmDialog`, `Toast`, `Tooltip`, `PageHeader`, `EmptyState`, `ErrorState`, `Spinner`, `Skeleton`,
`JsonViewer` (collapsible, copy button), `CodeBlock`, `FormField` (label, hint, error). Each has a
Storybook-free example page at `/settings/components` (dev only) and a Vitest + Testing Library test.
Components are accessible: labels, focus rings, keyboard operation, ARIA roles.

**R10 Settings.** Add `SESSION_TTL_HOURS`, `LOGIN_MAX_ATTEMPTS`, `COOKIE_SECURE`, `ADMIN_EMAIL`,
`ADMIN_PASSWORD` to `core/common/settings.py` and `.env.example`; web app adds `API_INTERNAL_URL`.

**R11 Docs and checks.** Write `docs/api/endpoints/auth.md` in the endpoint doc format and
`docs/architecture/web-app.md` (structure, conventions, how to add a page, how the client is generated,
auth flow diagram). The docs-check endpoint-coverage rules from SPEC-001 apply to the new routes.

## Contracts
- **API:** `POST /v1/auth/login`, `POST /v1/auth/logout`, `GET /v1/auth/me` → `docs/api/endpoints/auth.md`.
- **Data:** none (users table from SPEC-002; sessions live in Redis).
- **Interfaces:** `require_admin`, `ApiError` (TypeScript), tenancy middleware.

## Acceptance criteria
1. **Given** an empty `users` table, **when** I run `make create-admin` with valid env vars, **then** one
   admin exists with an argon2id hash; **when** I run it again, **then** it refuses; **with**
   `--reset-password` **then** the password changes. A password under 12 characters is rejected.
2. **Given** valid credentials, **when** I `POST /v1/auth/login`, **then** I get `200`, a `dp_session` cookie
   with `HttpOnly` and `SameSite=Lax` (and `Secure` when `APP_ENV=prod`), and a `csrf_token` in the body;
   Redis holds the session under the hashed id, never the raw id.
3. **Given** a wrong password and an unknown email, **then** both return an identical `401
   invalid_credentials` body.
4. **Given** 5 failed logins for one email and IP within 15 minutes, **then** the 6th attempt returns `429`
   with `Retry-After`; a correct login before the limit resets the counter.
5. **Given** no cookie, **when** I call `GET /v1/auth/me` or any other `/v1` route (except login and
   `system/info`), **then** I get `401 unauthenticated`; with a valid cookie, `/me` returns the user and a
   `csrf_token`.
6. **Given** a valid session, **when** I send a `POST` without `X-CSRF-Token` or with a wrong one, **then**
   I get `403 csrf_failed`; with the right token it succeeds; `GET` needs no token.
7. **Given** logout, **then** the Redis key is gone, the cookie is cleared, and `/me` returns `401`.
8. **Given** a session idle longer than the TTL (test with a short TTL), **then** it expires; activity
   extends it up to the 7-day absolute limit.
9. **Given** an authenticated request, **then** `current_tenant_id` is set for its duration and unset
   after, and log lines include `user_id`.
10. **Given** an unauthenticated browser, **when** I open `/connections`, **then** I am redirected to
    `/login?next=%2Fconnections`; after signing in I land on `/connections`; sign out returns me to `/login`.
11. **Given** the shell, **then** every nav item opens its placeholder with the right title and spec number,
    the active item is highlighted, and the sidebar is fully keyboard navigable.
12. **Given** the browser calls `/api/v1/auth/me` through the Next proxy, **then** it works with cookies and
    no CORS headers are present on API responses.
13. **Given** an API `401` during use, **then** the client redirects to `/login?next=<current path>`.
14. **Given** an unknown route and a thrown render error, **then** the 404 page and error boundary render.
15. **Given** a system with dark mode enabled, **then** the app renders in dark mode; the toggle overrides
    and persists.
16. **Given** Playwright with axe-core, **then** there are no serious or critical violations on `/login` and
    `/`.
17. **Given** every component in R9, **then** each has a passing Vitest test.
18. **Given** the OpenAPI spec changes without regenerating the client, **then** CI fails.
19. **Given** a clean checkout, **then** `make check` passes and the PR cites SPEC-003.

## Out of scope
User management, multiple users or roles beyond `admin`, password reset, SSO, MFA, any real content for
the placeholder pages, per-feature UI (added by each feature spec).

## Test plan
Unit: password hashing and policy, session store (with fake Redis clock), rate limiter, CSRF check, error
envelope for new codes. Integration (testcontainers Postgres + Redis): full login flow, protected routes,
logout, expiry, tenant context. Web: Vitest component tests; Playwright for redirects, login, navigation,
theme, 404, axe checks.

## Docs to update
`docs/api/endpoints/auth.md` (new), `docs/architecture/web-app.md` (new), `docs/api/README.md` (new error
codes, auth description), `docs/runbooks/local-dev.md` (create-admin step), `docs/specs/BACKLOG.md`
(003 `implemented`; note that UI parts of 004 and 005 depend on 003), `docs/api/openapi.yaml` (generated),
`CLAUDE.md` (add `make create-admin` to the command list), this spec (status `implemented`, links).

## Open questions
None.

## Implemented
- **R1 Admin creation:** `core/common/passwords.py` (argon2id hashing, policy, dummy-verify),
  `apps/api/cli.py` (`python -m apps.api.cli create_admin`, `--reset-password`), `make create-admin`
  (Makefile), `.env.example` (`ADMIN_EMAIL`/`ADMIN_PASSWORD` placeholders), `apps/api/main.py`
  (prod placeholder-password warning) (tests: `tests/unit/common/test_passwords.py`).
- **R2 Sessions:** `core/common/sessions.py` (`create_session`/`get_session`/`delete_session`, sliding
  TTL capped at `ABSOLUTE_MAX_SECONDS`) (tests: `tests/unit/common/test_sessions.py`,
  `tests/integration/test_auth_flow.py`).
- **R3 Auth endpoints:** `apps/api/routes/auth.py` (`POST /v1/auth/login`, `POST /v1/auth/logout`,
  `GET /v1/auth/me`), `core/common/rate_limit.py` (login rate limiter) (tests:
  `tests/unit/common/test_rate_limit.py`, `tests/integration/test_auth_flow.py`); doc:
  `docs/api/endpoints/auth.md`.
- **R4 Protection and CSRF:** `apps/api/deps.py` (`require_admin`, `AuthenticatedUser`),
  `apps/api/middleware.py` (`SessionMiddleware`: tenant context + `user_id` log field per request),
  `apps/api/errors.py` (`api_error()` for codes that don't follow 1:1 from HTTP status),
  `core/observability/logging.py` (`user_id_var`, additive) (tests:
  `tests/unit/api/test_require_admin.py`, `tests/unit/api/test_session_middleware.py`,
  `tests/unit/api/test_errors_custom_codes.py`, `tests/integration/test_auth_flow.py`); doc:
  `docs/api/README.md` (new codes).
- **R5 Same-origin proxy:** `apps/web/next.config.ts` (`rewrites()` for `/api/:path*`).
- **R6 Generated API client:** `apps/web/src/api/schema.d.ts` (generated), `apps/web/src/api/client.ts`
  (`apiClient`, `ApiError`, `unwrap()`), `apps/web/src/api/hooks.ts` (`useMe`/`useLogin`/`useLogout`,
  the pattern for later specs); doc: `docs/architecture/web-app.md`.
- **R7 CSRF on reload:** `apps/web/src/api/csrf.ts` (in-memory token), `useMe()` in `hooks.ts` sets it
  from `GET /v1/auth/me`.
- **R8 App shell:** `apps/web/proxy.ts` (Next 16's middleware convention; cookie-presence guard),
  `apps/web/app/(app)/layout.tsx` + `apps/web/src/api/server.ts` (server-validated session check,
  fails closed), `apps/web/app/(auth)/login/page.tsx`, `apps/web/src/components/layout/{Sidebar,TopBar,
  AppShell}.tsx`, `apps/web/src/components/theme.tsx`, `apps/web/src/components/placeholder-page.tsx` +
  one placeholder page per nav item under `apps/web/app/(app)/`, `apps/web/app/(app)/page.tsx`
  (dashboard), `apps/web/app/error.tsx`, `apps/web/app/not-found.tsx`, `apps/web/app/loading.tsx` and
  `apps/web/app/(app)/loading.tsx` (tests: `apps/web/tests/auth-guard.spec.ts`,
  `apps/web/tests/login-and-a11y.spec.ts`, `apps/web/tests/theme.spec.ts`).
- **R9 Shared components:** `apps/web/src/components/ui/*` (22 components, one file + one colocated
  Vitest test each), `apps/web/app/(app)/settings/components/page.tsx` and
  `apps/web/app/(app)/settings/components/showcase.tsx` (dev-only example page).
- **R10 Settings:** `core/common/settings.py` (`session_ttl_hours`, `login_max_attempts`,
  `cookie_secure`, `admin_email`, `admin_password`), `.env.example`, `apps/web` `API_INTERNAL_URL`
  (`next.config.ts`, `src/api/client.ts`, `src/api/server.ts`).
- **R11 Docs and checks:** `docs/api/endpoints/auth.md`, `docs/architecture/web-app.md` (both new).

### Flagged decisions (not in the original spec text, made while implementing)
- **Generated client location:** this spec's own text says `apps/web/src/api/`; SPEC-001's already-committed
  scaffold had instead set up its generated client under an *apps/web/lib/api-client* directory (Makefile
  `client` target, `package.json`'s `generate-client` script). Moved it to `apps/web/src/api/` to match this
  spec's text, since the docs are the source of truth over already-committed code (`docs/README.md`);
  updated the `generate-client` script accordingly.
- **`proxy.ts` not `middleware.ts`:** this repo pins Next.js 16, which renamed the middleware file
  convention to `proxy.ts` (same behavior, `export function proxy(...)` instead of `middleware(...)`);
  used the current convention rather than the now-deprecated one the spec text's wording assumed.
- **Login's one non-tenant-scoped query:** `POST /v1/auth/login` looks up the user by email directly
  (not through `tenant_select`), since establishing which tenant a request belongs to is exactly what
  login does — no tenant context can exist yet. Safe in v1 (exactly one tenant per SPEC-002 R7); a
  multi-tenant login would need a second identifier (subdomain, org slug) to scope it, which is out of
  v1 scope.
- **Standalone Playwright suite vs. a live backend:** the existing `web-tests` CI job (from SPEC-001)
  runs Playwright against the Next.js app alone, with no api/postgres/redis. The `(app)` layout's
  server-side session check therefore always fails closed there, so a fully authenticated
  navigation/sign-out Playwright flow isn't included in that standalone suite (see
  `docs/architecture/web-app.md`'s Testing section); what's covered there is everything that doesn't
  need a live backend (redirects, login form including a mocked failure, 404, theme, axe).
