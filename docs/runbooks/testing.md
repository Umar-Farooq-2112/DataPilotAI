---
status: implemented
owner: platform
last_reviewed: 2026-11-28
purpose: The test types in this repo and how to run each one.
---
# Testing

| Type | Location | Runs against | Command |
| --- | --- | --- | --- |
| Unit | `tests/unit/`, `tools/docs_check/tests/` | Nothing external; settings/logging/routes are exercised directly, docs checkers run against fixture directories | `make test-unit` |
| Integration | `tests/integration/` | Real Postgres/Redis started per-test via [testcontainers](https://testcontainers.com/) (requires Docker) | `make test-int` |
| Web smoke | `apps/web/tests/` | A production build of `apps/web`, started by Playwright | `cd apps/web && pnpm run test` |
| Docs checks | `tools/docs_check/` | The repo's own docs and generated OpenAPI spec | `make docs-check` |
| Chaos, evals, LLM contract | `tests/chaos/`, `tests/evals/`, `tests/llm_contract/` | Reserved for later specs (engine, builder, LLM gateway); empty in SPEC-001 | — |

`make check` runs lint + types + test (`test-unit` and `test-int`) + docs-check — everything CI
runs, in the same order.

## Notes
- Integration tests spin up real containers and take noticeably longer than unit tests; they
  need Docker running locally (CI runs them on `ubuntu-latest`, which has Docker preinstalled).
- `tests/integration/test_worker.py`'s SIGTERM test is skipped on Windows, since
  `subprocess.Popen.send_signal(SIGTERM)` hard-kills the process there instead of delivering a
  signal Python can catch; it runs normally in CI (Linux) and inside the `worker` container.
- The docs checkers are tested purely against fixture directories under
  `tools/docs_check/tests/fixtures/`, each rigged to make one checker fail on purpose, so they
  never depend on the real `docs/` tree happening to be in a particular (broken) state.
- `tools/docs_check/migration_heads.py`'s upgrade/downgrade check also spins up a throwaway
  Postgres container; this makes a plain `make docs-check` take a few extra seconds.
