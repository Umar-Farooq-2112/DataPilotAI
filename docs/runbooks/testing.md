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
| Chaos | `tests/chaos/` | Real `apps.worker.main` processes `SIGKILL`ed at random, against testcontainers Postgres/Redis (SPEC-007 R17) | `make test-chaos` |
| Perf | `tests/perf/` | Engine overhead per step, against testcontainers Postgres (SPEC-007 R17) | `make test-perf` |
| Evals | `tests/evals/`, `tools/kb_eval/` | A real Postgres connection (`--connection-id`), through the real engine (SPEC-020) | `make eval` or `uv run python -m tools.kb_eval.run --db <name> --connection-id <id> --tenant-id <id>` |
| LLM contract | `tests/llm_contract/` | Reserved for a later spec | — |

`make check` runs lint + types + test (`test-unit` and `test-int`) + docs-check — everything CI
runs, in the same order. `make test-chaos`/`make test-perf` are **not** part of `make check` or the
default CI pipeline (they're slow, and chaos is deliberately disruptive): their defaults
(`CHAOS_RUN_COUNT=20`, `PERF_P95_MS_BOUND=25`ms) make them runnable as a quick manual smoke check;
wiring a nightly job that sets `CHAOS_RUN_COUNT=1000` and `PERF_P95_MS_BOUND=10` (R17's actual
targets) is tracked as follow-up, not done by this spec. Both are POSIX-only (real `SIGKILL`/
process semantics): skipped on Windows, like `tests/integration/test_worker.py`.

## Notes
- `make eval` / `tools/kb_eval/run.py` defaults to `--llm-provider fake`: before starting any run
  it reads the real `model_routes` config and **refuses to start** unless every analyzer tier
  (`mid`, `small`) is actually the `fake` provider - it does not just skip its own cost estimate.
  This exists because of a real incident (2026-12-07): the flag alone didn't control the engine's
  actual provider, and a "zero-cost" run made real calls to Azure before anyone noticed. To run
  with the fake provider, point those `model_routes` rows at `fake` first (edit `config/llm.yaml`,
  `make seed-llm`); otherwise pass `--llm-provider real --confirm` and set `EVAL_BUDGET_USD` so
  the pre-flight estimate can actually block an over-budget run.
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
