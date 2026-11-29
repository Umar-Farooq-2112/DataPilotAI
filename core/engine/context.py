"""`StepContext` implementation (R15) and ancestor-context building (R4).

`build_ancestor_context` walks `parent_step_id` and merges each ancestor's output into the context
dict a node's `inputs` argument receives, exactly mirroring `core/workflows/validate.py`'s static
`Scope` construction: `{"trigger": ..., <node_id>: <output>, ...}`, with a `for_each` ancestor's
contribution replaced by `{"item": ..., "index": ...}` while inside its loop body.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.engine.models import Step
from core.engine.sideeffects import SideEffectRunner
from core.engine.storage import get_payload

_MAX_WALK = 10_000  # defensive bound; workflows have at most MAX_NODES steps in any one chain


async def _load_payload(
    session: AsyncSession, inline: dict[str, Any] | None, ref: str | None
) -> dict[str, Any]:
    if inline is not None:
        return inline
    if ref is not None:
        return await get_payload(ref)
    return {}


async def build_ancestor_context(
    session: AsyncSession, step: Step, *, trigger_payload: dict[str, Any]
) -> dict[str, Any]:
    context: dict[str, Any] = {"trigger": trigger_payload}
    child = step
    seen: set[str] = set()
    steps = 0
    while child.parent_step_id is not None:
        steps += 1
        if steps > _MAX_WALK or child.parent_step_id in seen:
            break
        seen.add(child.parent_step_id)
        parent = await session.get(Step, child.parent_step_id)
        if parent is None:
            break
        parent_output = await _load_payload(session, parent.output, parent.output_ref)
        if (
            parent.node_type == "for_each"
            and child.parent_step_id == parent.id
            and child.item_index is not None
        ):
            items = parent_output.get("items", [])
            index = child.item_index
            item_value = items[index] if 0 <= index < len(items) else None
            context[parent.node_id] = {"item": item_value, "index": index}
        else:
            context[parent.node_id] = parent_output
        child = parent
    return context


@dataclass(frozen=True)
class RunInfo:
    """`ctx.run` (R15): ids, mode, kind and the trigger payload."""

    run_id: str
    agent_id: str | None
    workflow_id: str | None
    mode: str
    kind: str
    trigger_type: str
    trigger_payload: dict[str, Any]


class EngineStepContext:
    """The concrete `StepContext` passed to every node's `run` (R15)."""

    def __init__(
        self,
        *,
        db: Any,
        llm: Any,
        run: RunInfo,
        side_effect_runner: SideEffectRunner,
        logger: Any,
        signal_payload: dict[str, Any] | None = None,
    ) -> None:
        self._db = db
        self._llm = llm
        self._run = run
        self._side_effect_runner = side_effect_runner
        self._logger = logger
        self._signal_payload = signal_payload
        self._suspend_request: tuple[str, str, int] | None = None

    @property
    def db(self) -> Any:
        return self._db

    @property
    def llm(self) -> Any:
        return self._llm

    @property
    def run(self) -> RunInfo:
        return self._run

    @property
    def signal(self) -> dict[str, Any] | None:
        return self._signal_payload

    async def side_effect(
        self, kind: str, fingerprint: str, fn: Any, *, reconcile: Any = None
    ) -> Any:
        return await self._side_effect_runner(kind, fingerprint, fn, reconcile=reconcile)

    async def suspend(self, kind: str, ref: str, *, timeout: int = 7 * 86_400) -> None:  # noqa: ASYNC109
        from core.engine.errors import StepSuspended

        raise StepSuspended(kind, ref, timeout_seconds=timeout)

    async def log(self, message: str, **fields: Any) -> None:
        # `core/observability/logging.py`'s formatter only carries the fixed context vars
        # (tenant_id/run_id/step_id/request_id/user_id, already set by the runner via
        # `log_context`); any node-supplied fields are appended to the message itself since the
        # stdlib `Logger` this wraps has no generic "extra structured fields" sink.
        self._logger.info(f"{message} {fields}" if fields else message)


def build_side_effect_runner(
    session_factory: async_sessionmaker[Any], *, run_id: str, step_id: str, item_index: int | None
) -> SideEffectRunner:
    return SideEffectRunner(
        session_factory=session_factory, run_id=run_id, step_id=step_id, item_index=item_index
    )


__all__ = [
    "build_ancestor_context",
    "RunInfo",
    "EngineStepContext",
    "build_side_effect_runner",
]
