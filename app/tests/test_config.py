from pydantic import SecretStr

from kangaroo.config import (
    NVIDIA_BASE_URL,
    NVIDIA_DEFAULT_MODEL,
    OPENAI_BASE_URL,
    OPENAI_DEFAULT_MODEL,
    OPENROUTER_BASE_URL,
    OPENROUTER_DEFAULT_MODEL,
    XAI_BASE_URL,
    XAI_DEFAULT_MODEL,
    Role,
    Settings,
)


def make_settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_role_model_falls_back_to_default() -> None:
    settings = make_settings(kangaroo_model_default="base", kangaroo_model_adjudicator="judge")

    assert settings.model_for(Role.INTAKE) == "base"
    assert settings.model_for(Role.ADJUDICATOR) == "judge"


def test_async_database_url_uses_psycopg_driver() -> None:
    settings = make_settings()
    settings.database_url = SecretStr("postgresql://u:p@host/db?sslmode=require")

    assert settings.async_database_url == "postgresql+psycopg://u:p@host/db?sslmode=require"


def test_detects_openrouter_key() -> None:
    settings = make_settings(openrouter_api_key=SecretStr("or-key"))

    assert settings.llm_provider == "openrouter"
    assert settings.effective_llm_base_url == OPENROUTER_BASE_URL
    assert settings.llm_api_key.get_secret_value() == "or-key"
    assert settings.model_for(Role.INTAKE) == OPENROUTER_DEFAULT_MODEL


def test_detects_xai_key() -> None:
    settings = make_settings(xai_api_key=SecretStr("xai-key"))

    assert settings.llm_provider == "xai"
    assert settings.effective_llm_base_url == XAI_BASE_URL
    assert settings.llm_api_key.get_secret_value() == "xai-key"
    assert settings.model_for(Role.INTAKE) == XAI_DEFAULT_MODEL


def test_detects_openai_key() -> None:
    settings = make_settings(openai_api_key=SecretStr("sk-test"))

    assert settings.llm_provider == "openai"
    assert settings.effective_llm_base_url == OPENAI_BASE_URL
    assert settings.llm_api_key.get_secret_value() == "sk-test"
    assert settings.model_for(Role.INTAKE) == OPENAI_DEFAULT_MODEL


def test_openrouter_wins_when_multiple_keys_set() -> None:
    settings = make_settings(
        openrouter_api_key=SecretStr("or-key"),
        xai_api_key=SecretStr("xai-key"),
    )

    assert settings.llm_provider == "openrouter"
    assert settings.llm_api_key.get_secret_value() == "or-key"


def test_explicit_base_url_selects_xai_key() -> None:
    settings = make_settings(
        llm_base_url=XAI_BASE_URL,
        openrouter_api_key=SecretStr("or-key"),
        xai_api_key=SecretStr("xai-key"),
        kangaroo_model_default="grok-3-mini",
    )

    assert settings.llm_provider == "xai"
    assert settings.llm_api_key.get_secret_value() == "xai-key"
    assert settings.model_for(Role.INTAKE) == "grok-3-mini"


def test_xai_replaces_openrouter_free_default_model() -> None:
    settings = make_settings(
        xai_api_key=SecretStr("xai-key"),
        kangaroo_model_default=OPENROUTER_DEFAULT_MODEL,
    )

    assert settings.model_for(Role.ADJUDICATOR) == XAI_DEFAULT_MODEL


def test_detects_nvidia_key_and_model_override() -> None:
    settings = make_settings(nvidia_api_key=SecretStr("nv-key"))

    assert settings.llm_provider == "nvidia"
    assert settings.effective_llm_base_url == NVIDIA_BASE_URL
    assert settings.llm_api_key.get_secret_value() == "nv-key"
    assert settings.model_for(Role.INTAKE) == NVIDIA_DEFAULT_MODEL

    settings = make_settings(nvidia_api_key=SecretStr("nv-key"), nvidia_model="nvidia/other")
    assert settings.model_for(Role.INTAKE) == "nvidia/other"


def test_nvidia_base_url_sends_the_nvidia_key_not_another_provider_key() -> None:
    settings = make_settings(
        llm_base_url=NVIDIA_BASE_URL,
        xai_api_key=SecretStr("xai-key"),
        nvidia_api_key=SecretStr("nv-key"),
    )

    assert settings.llm_provider == "nvidia"
    assert settings.llm_api_key.get_secret_value() == "nv-key"
