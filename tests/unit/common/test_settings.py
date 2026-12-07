from collections.abc import Iterator

import pytest

from core.common.settings import Settings, SettingsError, get_settings
from tests.conftest import DEFAULT_ENV as REQUIRED_ENV


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def full_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in REQUIRED_ENV.items():
        monkeypatch.setenv(key, value)


def test_loads_with_all_required_vars(full_env: None) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.app_env == REQUIRED_ENV["APP_ENV"]
    assert settings.database_url == REQUIRED_ENV["DATABASE_URL"]
    assert settings.s3_secret_key.get_secret_value() == "minioadmin"


def test_log_llm_content_defaults_false(full_env: None) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.log_llm_content is False


def test_eval_budget_usd_defaults_to_no_check(full_env: None) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.eval_budget_usd is None


def test_eval_budget_usd_reads_from_env(
    monkeypatch: pytest.MonkeyPatch, full_env: None
) -> None:
    monkeypatch.setenv("EVAL_BUDGET_USD", "5.00")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.eval_budget_usd == 5.00


def test_rejects_unknown_app_env(monkeypatch: pytest.MonkeyPatch, full_env: None) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    with pytest.raises(SettingsError):
        Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize("missing", sorted(REQUIRED_ENV))
def test_missing_required_var_fails_with_its_name(
    monkeypatch: pytest.MonkeyPatch, full_env: None, missing: str
) -> None:
    monkeypatch.delenv(missing, raising=False)
    with pytest.raises(SettingsError) as exc_info:
        Settings(_env_file=None)  # type: ignore[call-arg]
    assert missing in str(exc_info.value)


def test_get_settings_is_cached(full_env: None) -> None:
    assert get_settings() is get_settings()
