"""Budget estimation and the (log-only by default) enforcement check (R4).

**Decision (flagged as an ambiguity resolution):** the spec gives a token estimate formula but
not how it becomes a dollar figure to compare against `LLM_RUN_BUDGET_USD`. This module converts
the token estimate to dollars using the candidate's current `model_prices` row (treating the whole
estimate as input-priced, since output tokens aren't known yet); with no price row, the estimate is
`0.0` and the check never blocks on an unpriced model.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.llm_gateway.cost import latest_price
from core.llm_gateway.models import CostEntry
from core.llm_gateway.types import GenerateRequest


def estimate_tokens(req: GenerateRequest) -> int:
    text_len = len(req.system or "")
    for message in req.messages:
        for part in message.content:
            if part.type == "text":
                text_len += len(part.text)
    return text_len // 4 + req.max_output_tokens


async def estimate_cost_usd(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    provider_kind: str,
    model: str,
    estimated_tokens: int,
) -> float:
    price = await latest_price(session_factory, provider_kind=provider_kind, model=model)
    if price is None:
        return 0.0
    return (estimated_tokens / 1_000_000) * float(price.input_per_mtok)


async def run_spend_so_far(
    session_factory: async_sessionmaker[AsyncSession], *, run_id: str
) -> float:
    async with session_factory() as session:
        stmt = select(func.coalesce(func.sum(CostEntry.usd), 0)).where(CostEntry.run_id == run_id)
        return float((await session.execute(stmt)).scalar_one())
