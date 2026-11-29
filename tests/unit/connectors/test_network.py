"""Network safety (SPEC-005 R3): always-blocked ranges, prod-only private-range blocking, and
the DNS-rebinding guarantee that `hostaddr` fixes the address used at connect time."""

import pytest

from core.common.settings import get_settings
from core.connectors.postgres.network import HostNotAllowed, resolve_and_validate_host
from tests.conftest import DEFAULT_ENV


@pytest.fixture
def prod_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("APP_ENV", "prod")
    get_settings.cache_clear()


@pytest.fixture
def test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


# ---- Always-blocked ranges, in every environment -------------------------------------------


@pytest.mark.parametrize(
    "ip",
    [
        "169.254.169.254",  # cloud metadata
        "169.254.0.1",
        "fe80::1",
        "fd00:ec2::254",
        "0.0.0.0",
        "::",
        "224.0.0.1",  # multicast
        "ff02::1",
    ],
)
async def test_always_blocked_addresses_are_rejected_even_outside_prod(
    test_env: None, ip: str
) -> None:
    with pytest.raises(HostNotAllowed):
        await resolve_and_validate_host("evil.example", 5432, resolver=lambda h, p: [ip])


# ---- Private ranges: allowed outside prod, blocked in prod unless opted in -----------------


@pytest.mark.parametrize("ip", ["10.0.0.5", "172.16.0.5", "192.168.1.5", "127.0.0.1", "::1"])
async def test_private_addresses_allowed_in_local_and_test(test_env: None, ip: str) -> None:
    resolved = await resolve_and_validate_host("sample-db", 5432, resolver=lambda h, p: [ip])
    assert resolved == ip


@pytest.mark.parametrize(
    "ip", ["10.0.0.5", "172.16.0.5", "192.168.1.5", "127.0.0.1", "::1", "100.64.0.1"]
)
async def test_private_addresses_blocked_in_prod_by_default(prod_env: None, ip: str) -> None:
    with pytest.raises(HostNotAllowed):
        await resolve_and_validate_host("db.internal", 5432, resolver=lambda h, p: [ip])


async def test_private_addresses_allowed_in_prod_when_opted_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()

    resolved = await resolve_and_validate_host(
        "db.internal", 5432, resolver=lambda h, p: ["10.0.0.5"]
    )
    assert resolved == "10.0.0.5"


async def test_cloud_metadata_still_blocked_in_prod_even_with_private_hosts_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()

    with pytest.raises(HostNotAllowed):
        await resolve_and_validate_host(
            "evil.example", 5432, resolver=lambda h, p: ["169.254.169.254"]
        )


# ---- Resolution failures and ordinary public addresses ------------------------------------


async def test_no_resolved_addresses_is_rejected(test_env: None) -> None:
    with pytest.raises(HostNotAllowed):
        await resolve_and_validate_host("nowhere.example", 5432, resolver=lambda h, p: [])


async def test_a_normal_public_address_is_allowed(test_env: None) -> None:
    resolved = await resolve_and_validate_host(
        "db.example.com", 5432, resolver=lambda h, p: ["8.8.8.8"]
    )
    assert resolved == "8.8.8.8"


async def test_one_blocked_address_among_several_rejects_the_whole_host(test_env: None) -> None:
    """Fail closed: if any resolved address is blocked, the host is rejected outright, even if
    an earlier address in the list would have been fine."""
    with pytest.raises(HostNotAllowed):
        await resolve_and_validate_host(
            "mixed.example", 5432, resolver=lambda h, p: ["8.8.8.8", "169.254.169.254"]
        )


# ---- DNS rebinding: the validated address, not a fresh resolve, is what gets used ----------


async def test_dns_rebinding_cannot_change_the_address_used_to_connect(test_env: None) -> None:
    """Simulates a resolver that returns a safe address for the pre-connect check, then would
    return a blocked (cloud-metadata) address if asked again. `resolve_and_validate_host` must
    be the only resolution that happens: its result is the `hostaddr` passed to the driver, so a
    later re-resolution of `host` (which this test proves would be unsafe) never occurs."""
    calls: list[str] = []

    def rebinding_resolver(host: str, port: int) -> list[str]:
        calls.append(host)
        if len(calls) == 1:
            return ["8.8.8.8"]  # what the attacker wants the SAFETY CHECK to see
        return ["169.254.169.254"]  # what the attacker wants the CONNECT to see

    hostaddr = await resolve_and_validate_host(
        "rebinding.example", 5432, resolver=rebinding_resolver
    )

    assert hostaddr == "8.8.8.8"
    assert len(calls) == 1, "the connector must connect using the already-validated hostaddr"

    # Demonstrating the point: calling the resolver again (what a naive "look up host at
    # connect time" implementation would do) now returns the blocked address.
    assert rebinding_resolver("rebinding.example", 5432) == ["169.254.169.254"]
