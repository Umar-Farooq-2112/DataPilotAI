"""`compute_usd` prices input, cached-input and output tokens separately (R5, acceptance 9)."""

from datetime import UTC, datetime

from core.llm_gateway.cost import compute_usd
from core.llm_gateway.models import ModelPrice


def _price(**overrides: object) -> ModelPrice:
    defaults: dict[str, object] = dict(
        id="mp_1",
        tenant_id="ten_1",
        provider_kind="openai",
        model="m",
        input_per_mtok=2.0,
        output_per_mtok=8.0,
        cached_input_per_mtok=0.5,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )
    defaults.update(overrides)
    return ModelPrice(**defaults)


def test_prices_input_and_output_at_their_own_rate() -> None:
    price = _price()
    usd = compute_usd(price, input_tokens=1_000_000, output_tokens=1_000_000, cached_input_tokens=0)
    assert usd == 2.0 + 8.0


def test_cached_tokens_priced_at_the_cached_rate_not_the_input_rate() -> None:
    price = _price()
    usd = compute_usd(price, input_tokens=1_000_000, output_tokens=0, cached_input_tokens=1_000_000)
    # all tokens were cached: billable (non-cached) input is 0, cached priced at 0.5/mtok
    assert usd == 0.5


def test_mixed_cached_and_regular_input() -> None:
    price = _price()
    usd = compute_usd(price, input_tokens=1_000_000, output_tokens=0, cached_input_tokens=400_000)
    # 600k regular @ 2.0/mtok + 400k cached @ 0.5/mtok
    assert abs(usd - (0.6 * 2.0 + 0.4 * 0.5)) < 1e-9


def test_zero_tokens_cost_nothing() -> None:
    price = _price()
    assert compute_usd(price, input_tokens=0, output_tokens=0, cached_input_tokens=0) == 0.0
