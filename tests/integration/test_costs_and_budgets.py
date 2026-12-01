"""SPEC-014 AC1/AC2/AC3/AC5/AC6: cost aggregation and the budget evaluator against a real
Postgres (testcontainers) -- the part that cannot be exercised with pure unit tests, since it
depends on real SQL (JSONB date casts, aggregate functions) and real `cost_entries`/`budgets`
rows. Exercises the service layer directly (`core.observability.costs`/`budgets`), not the HTTP
API -- the routes themselves are thin wrappers already covered by this spec's unit tests and by
`tools/docs_check`'s endpoint/field-table checks.

Needs Docker (testcontainers Postgres); not run in this environment -- see this spec's
"Implemented" section.
"""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from testcontainers.community.postgres import PostgresContainer

# core.common.registry's whole job is importing every module's models.py so the shared Base sees
# one complete schema; without it, this file's few direct model imports leave `Agent.connection_id`
# unable to resolve its FK to `connections.id` at mapper-configuration time.
import core.common.registry  # noqa: F401
from core.common.ids import new_id
from core.common.models import Project, Tenant
from core.common.tenancy import tenant_context
from core.connectors.models import Connection
from core.engine.models import Run, Step
from core.llm_gateway.models import CostEntry
from core.observability.budgets import evaluate_budgets, period_spend
from core.observability.costs import price_coverage_warnings, query_costs, query_run_cost
from core.observability.models import Budget
from core.workflows.models import Agent
from tests.conftest import DEFAULT_ENV


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest.fixture
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    with PostgresContainer(
        "postgres:16-alpine", username="datapilot", password="datapilot", dbname="datapilot"
    ) as postgres:
        url = postgres.get_connection_url().replace("psycopg2", "psycopg")
        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = url
        subprocess.run(  # noqa: ASYNC221 (one-time fixture setup, nothing else is running)
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )
        engine = create_async_engine(url)
        try:
            yield async_sessionmaker(engine)
        finally:
            await engine.dispose()


@pytest.fixture
async def tenant_and_agent(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[tuple[str, str]]:
    async with session_factory() as session:
        tenant_id = new_id("ten")
        session.add(Tenant(id=tenant_id, name="Acme"))
        # Flush before adding Project: SQLAlchemy's flush-order sort doesn't always order a bare
        # FK-column dependency (no declared `relationship()`) ahead of the row that needs it in
        # one batch; `core/common/bootstrap.py`'s `ensure_defaults()` does the same for this exact
        # reason.
        await session.flush()
        project_id = new_id("prj")
        session.add(Project(id=project_id, tenant_id=tenant_id, name="Default"))
        connection_id = new_id("conn")
        session.add(
            Connection(
                id=connection_id,
                tenant_id=tenant_id,
                project_id=project_id,
                name="c1",
                engine="postgres",
                host="localhost",
                port=5432,
                database="d",
                read_secret_ref=f"secret://connections/{connection_id.lower()}/read",
            )
        )
        await session.flush()
        agent_id = new_id("agt")
        session.add(
            Agent(
                id=agent_id,
                tenant_id=tenant_id,
                project_id=project_id,
                connection_id=connection_id,
                name="agent-1",
                status="live",
            )
        )
        await session.commit()
    yield tenant_id, agent_id


async def _make_run(
    session_factory: async_sessionmaker[AsyncSession], *, tenant_id: str, agent_id: str
) -> str:
    async with session_factory() as session:
        run_id = new_id("run")
        session.add(
            Run(
                id=run_id,
                tenant_id=tenant_id,
                kind="agent",
                agent_id=agent_id,
                workflow_id=None,
                mode="live",
                trigger_type="manual",
                status="succeeded",
                definition={},
            )
        )
        await session.commit()
    return run_id


async def _make_step(
    session_factory: async_sessionmaker[AsyncSession], *, tenant_id: str, run_id: str
) -> str:
    async with session_factory() as session:
        step_id = new_id("stp")
        session.add(
            Step(
                id=step_id,
                tenant_id=tenant_id,
                run_id=run_id,
                node_id="n1",
                node_type="ai_step",
                status="succeeded",
            )
        )
        await session.commit()
    return step_id


async def _add_cost_entry(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: str,
    run_id: str | None,
    step_id: str | None,
    provider: str,
    model: str,
    usd: float,
    tokens_in: int = 100,
    tokens_out: int = 50,
    status: str = "ok",
    created_at: datetime | None = None,
) -> None:
    async with session_factory() as session:
        session.add(
            CostEntry(
                id=new_id("cost"),
                tenant_id=tenant_id,
                run_id=run_id,
                step_id=step_id,
                purpose="test",
                provider=provider,
                model=model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cached_tokens=0,
                usd=usd,
                latency_ms=100,
                status=status,
                error_class=None,
                **({"created_at": created_at} if created_at else {}),
            )
        )
        await session.commit()


async def test_group_by_model_and_provider_sum_to_the_total(
    session_factory: async_sessionmaker[AsyncSession], tenant_and_agent: tuple[str, str]
) -> None:
    """AC1: an independent sum matches the groups' total, for every group_by dimension."""
    tenant_id, agent_id = tenant_and_agent
    run_id = await _make_run(session_factory, tenant_id=tenant_id, agent_id=agent_id)
    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=run_id,
            step_id=None,
            provider="openai",
            model="gpt-5",
            usd=1.5,
        )
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=run_id,
            step_id=None,
            provider="anthropic",
            model="claude-5",
            usd=2.5,
        )

        async with session_factory() as session:
            start = datetime.now(UTC) - timedelta(days=1)
            end = datetime.now(UTC) + timedelta(days=1)
            by_model = await query_costs(session, group_by="model", start=start, end=end)
            by_provider = await query_costs(session, group_by="provider", start=start, end=end)

    assert by_model.total_usd == pytest.approx(4.0)
    assert sum(g.usd for g in by_model.groups) == pytest.approx(by_model.total_usd)
    assert by_provider.total_usd == pytest.approx(4.0)
    assert sum(g.usd for g in by_provider.groups) == pytest.approx(by_provider.total_usd)


async def test_group_by_day_zero_fills_empty_days(
    session_factory: async_sessionmaker[AsyncSession], tenant_and_agent: tuple[str, str]
) -> None:
    """AC2."""
    tenant_id, agent_id = tenant_and_agent
    run_id = await _make_run(session_factory, tenant_id=tenant_id, agent_id=agent_id)
    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=run_id,
            step_id=None,
            provider="openai",
            model="gpt-5",
            usd=1.0,
        )
        async with session_factory() as session:
            start = datetime.now(UTC) - timedelta(days=3)
            end = datetime.now(UTC) + timedelta(days=1)
            result = await query_costs(session, group_by="day", start=start, end=end)

    assert len(result.groups) >= 3
    assert any(g.usd == 0.0 for g in result.groups)


async def test_run_cost_per_step_sums_equal_run_cost_usd(
    session_factory: async_sessionmaker[AsyncSession], tenant_and_agent: tuple[str, str]
) -> None:
    """AC3."""
    tenant_id, agent_id = tenant_and_agent
    run_id = await _make_run(session_factory, tenant_id=tenant_id, agent_id=agent_id)
    step_id = await _make_step(session_factory, tenant_id=tenant_id, run_id=run_id)
    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=run_id,
            step_id=step_id,
            provider="openai",
            model="gpt-5",
            usd=0.75,
        )
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=run_id,
            step_id=step_id,
            provider="openai",
            model="gpt-5",
            usd=0.25,
        )
        async with session_factory() as session:
            # Mirrors what core/engine/materialize.py does when a step finishes.
            run = await session.get(Run, run_id)
            assert run is not None
            run.cost_usd = 1.0
            await session.commit()

        async with session_factory() as session:
            result = await query_run_cost(session, run_id)

    assert result is not None
    assert result.total_usd == pytest.approx(1.0)
    assert result.run_cost_usd == pytest.approx(1.0)
    assert sum(s.usd for s in result.steps) == pytest.approx(result.total_usd)


async def test_price_coverage_warning_flags_zero_cost_with_tokens(
    session_factory: async_sessionmaker[AsyncSession], tenant_and_agent: tuple[str, str]
) -> None:
    tenant_id, agent_id = tenant_and_agent
    run_id = await _make_run(session_factory, tenant_id=tenant_id, agent_id=agent_id)
    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=run_id,
            step_id=None,
            provider="jev",
            model="unpriced-model",
            usd=0.0,
            tokens_in=500,
        )
        async with session_factory() as session:
            warnings = await price_coverage_warnings(
                session, since=datetime.now(UTC) - timedelta(days=1)
            )

    assert any(w.provider == "jev" and w.model == "unpriced-model" for w in warnings)


async def test_budget_evaluator_notifies_once_per_threshold_per_day(
    session_factory: async_sessionmaker[AsyncSession], tenant_and_agent: tuple[str, str]
) -> None:
    """AC5: an 80% notification and (once spend crosses 100%) a 100% notification, each exactly
    once per day, with a fake clock; a repeat tick at the same spend is a no-op; disabling the
    budget stops further notifications; the next day, the same spend notifies again (a new period).

    `evaluate_budgets` picks the strictest threshold crossed *at evaluation time* (R2: "once per
    period per threshold") -- it doesn't retroactively fire a lower threshold once a higher one has
    already fired, so this drives spend up in two steps (85% then 120%) to see both fire."""
    tenant_id, _agent_id = tenant_and_agent
    day = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)

    async with session_factory() as session:
        budget_id = new_id("bud")
        session.add(
            Budget(
                id=budget_id,
                tenant_id=tenant_id,
                scope="tenant",
                agent_id=None,
                period="day",
                limit_usd=1.0,
                warn_pct=80,
                enabled=True,
            )
        )
        await session.commit()

    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=None,
            step_id=None,
            provider="openai",
            model="gpt-5",
            usd=0.85,
            created_at=day,
        )

    clock = FakeClock(day)
    created_warn = await evaluate_budgets(session_factory, clock=clock)
    created_warn_again = await evaluate_budgets(session_factory, clock=clock)
    assert created_warn == 1  # budget_warning at 80%
    assert created_warn_again == 0  # same tick, same period: no-op

    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=None,
            step_id=None,
            provider="openai",
            model="gpt-5",
            usd=0.35,
            created_at=day,
        )
    created_exceeded = await evaluate_budgets(session_factory, clock=clock)
    assert created_exceeded == 1  # budget_exceeded at 120%

    from sqlalchemy import select

    from core.notifications.models import Notification

    async with session_factory() as session:
        with tenant_context(tenant_id):
            rows = (
                (
                    await session.execute(
                        select(Notification).where(Notification.tenant_id == tenant_id)
                    )
                )
                .scalars()
                .all()
            )
    kinds = sorted(r.kind for r in rows)
    assert kinds == ["budget_exceeded", "budget_warning"]

    # The next day: fresh spend over the limit again -> notifies again (a new period_key, so the
    # previous day's idem_key doesn't suppress it).
    next_day = day + timedelta(days=1)
    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=None,
            step_id=None,
            provider="openai",
            model="gpt-5",
            usd=1.5,
            created_at=next_day,
        )
    created_next_day = await evaluate_budgets(session_factory, clock=FakeClock(next_day))
    assert created_next_day == 1  # straight to budget_exceeded (150% on the first evaluation)

    # Disabling the budget stops it, even with fresh over-limit spend that day.
    third_day = next_day + timedelta(days=1)
    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=None,
            step_id=None,
            provider="openai",
            model="gpt-5",
            usd=2.0,
            created_at=third_day,
        )
    async with session_factory() as session:
        row = await session.get(Budget, budget_id)
        assert row is not None
        row.enabled = False
        await session.commit()
    created_after_disable = await evaluate_budgets(session_factory, clock=FakeClock(third_day))
    assert created_after_disable == 0


async def test_period_spend_scopes_to_agent_when_agent_budget(
    session_factory: async_sessionmaker[AsyncSession], tenant_and_agent: tuple[str, str]
) -> None:
    tenant_id, agent_id = tenant_and_agent
    run_id = await _make_run(session_factory, tenant_id=tenant_id, agent_id=agent_id)
    with tenant_context(tenant_id):
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=run_id,
            step_id=None,
            provider="openai",
            model="gpt-5",
            usd=2.0,
        )
        # A cost entry with no run (e.g. an internal call) must not count toward an agent budget.
        await _add_cost_entry(
            session_factory,
            tenant_id=tenant_id,
            run_id=None,
            step_id=None,
            provider="openai",
            model="gpt-5",
            usd=5.0,
        )
        # Captured after both entries are inserted: their `created_at` is the database's own
        # `now()`, which can land a few milliseconds after a `now` captured beforehand, causing
        # `period_spend`'s `created_at <= now` to wrongly exclude them.
        now = datetime.now(UTC)
        async with session_factory() as session:
            budget = Budget(
                id=new_id("bud"),
                tenant_id=tenant_id,
                scope="agent",
                agent_id=agent_id,
                period="day",
                limit_usd=10.0,
                enabled=True,
            )
            spend = await period_spend(session, budget, now=now)

    assert spend == pytest.approx(2.0)
