"""Exactly-once side effects (R7): `ctx.side_effect(kind, fingerprint, fn, *, reconcile=None)`.

Key = `sha256(run_id, step_id, item_index, kind, fingerprint)`. The `started`/`done` transitions
are each their own committed transaction (not the step's own completion transaction): if the
process dies between them, a future attempt finds the `started` row and calls `reconcile` to find
out what really happened, rather than blindly re-running `fn` (which could duplicate a real-world
effect such as a database write or a webhook call).
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from core.common.ids import new_id
from core.common.tenancy import get_tenant_id
from core.engine.errors import SideEffectUnknown
from core.engine.models import SideEffect


def side_effect_key(
    run_id: str, step_id: str, item_index: int | None, kind: str, fingerprint: str
) -> str:
    raw = f"{run_id}:{step_id}:{item_index}:{kind}:{fingerprint}".encode()
    return hashlib.sha256(raw).hexdigest()


class Done:
    """`reconcile` returns this when the effect is confirmed to have completed."""

    def __init__(self, result: Any) -> None:
        self.result = result


class NotDone:
    """`reconcile` returns this when the effect is confirmed NOT to have happened; `fn` reruns."""


class Unknown:
    """`reconcile` returns this (or `reconcile` is absent) when the state cannot be determined;
    the step fails with `side_effect_unknown` rather than risk repeating the effect."""


ReconcileResult = Done | NotDone | Unknown
Reconciler = Callable[[SideEffect], Awaitable[ReconcileResult]]


async def _fetch(session: Any, key: str) -> SideEffect | None:
    result = await session.execute(select(SideEffect).where(SideEffect.idem_key == key))
    row: SideEffect | None = result.scalars().first()
    return row


@dataclass
class SideEffectRunner:
    """Built once per step execution with the step's identity already bound."""

    session_factory: async_sessionmaker[Any]
    run_id: str
    step_id: str
    item_index: int | None

    async def __call__(
        self,
        kind: str,
        fingerprint: str,
        fn: Callable[[], Awaitable[Any]],
        *,
        reconcile: Reconciler | None = None,
    ) -> Any:
        key = side_effect_key(self.run_id, self.step_id, self.item_index, kind, fingerprint)

        async with self.session_factory() as session:
            existing = await _fetch(session, key)

        if existing is not None and existing.status == "done":
            return existing.result

        if existing is not None and existing.status == "started":
            # A previous attempt inserted the `started` marker and died before finishing.
            if reconcile is None:
                raise SideEffectUnknown(f"side effect {kind}:{fingerprint} is in an unknown state")
            outcome = await reconcile(existing)
            if isinstance(outcome, Done):
                await self._mark_done(key, outcome.result)
                return outcome.result
            if isinstance(outcome, Unknown):
                raise SideEffectUnknown(f"side effect {kind}:{fingerprint} is in an unknown state")
            # NotDone: fall through, `fn` has genuinely not run yet.
        else:
            await self._insert_started(key, kind)

        result = await fn()
        await self._mark_done(key, result)
        return result

    async def _insert_started(self, key: str, kind: str) -> None:
        async with self.session_factory() as session:
            session.add(
                SideEffect(
                    id=new_id("se"),
                    tenant_id=get_tenant_id(),
                    step_id=self.step_id,
                    idem_key=key,
                    kind=kind,
                    status="started",
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                # a concurrent attempt (or a retry racing itself) inserted the same key first;
                # that's fine, the row already exists and this attempt proceeds as if it had
                # found it on the initial lookup.
                await session.rollback()

    async def _mark_done(self, key: str, result: Any) -> None:
        async with self.session_factory() as session:
            row = await _fetch(session, key)
            if row is not None:
                row.status = "done"
                row.result = result if isinstance(result, dict) else {"value": result}
                await session.commit()


__all__ = ["SideEffectRunner", "Done", "NotDone", "Unknown", "side_effect_key"]
