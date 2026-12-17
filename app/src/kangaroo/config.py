"""Application settings, read from the environment and an env file.

Local dev reads app/.env. With KANGAROO_ENV=prod, app/.env.prod is read instead,
for running migrations against the deployed (Neon) database.
Real environment variables always win over either file.

Architecture
------------
    [app.py, seed.py, evaluation/*]
          |                   |
          v                   v
    get_settings()      setup_logging() --> RichHandler on the root and uvicorn loggers
    (lru_cache)
          |
          v
    Settings() <-- env vars + ENV_FILE (.env, or .env.prod when KANGAROO_ENV=prod)
      |
      |  derived properties (A --> B: A reads B)
      +-- llm_provider              LLM_BASE_URL host, else the first API key set
      +-- effective_llm_base_url --> llm_provider
      +-- llm_api_key -----------> llm_provider
      +-- model_for(Role) -------> provider_default_model --> llm_provider
      +-- async_database_url        DATABASE_URL rewritten for psycopg
      +-- github_app_key            GITHUB_APP_PRIVATE_KEY_FILE's text, else the env value
      +-- fixes_missing --> github_app_key   what ticket fixes still need (app, sandbox key)

    consumers: [ai/llm.py] OpenAICompatibleModels reads the LLM properties and model_for();
               [app.py, seed.py] pass async_database_url to make_engine() [db/postgres.py]
"""

import logging
import os
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict
from rich.console import Console
from rich.logging import RichHandler

APP_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = APP_DIR.parent
DATA_DIR = REPO_DIR / "data"
ENV_FILE = APP_DIR / (".env.prod" if os.environ.get("KANGAROO_ENV") == "prod" else ".env")

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
XAI_BASE_URL = "https://api.x.ai/v1"
OPENAI_BASE_URL = "https://api.openai.com/v1"
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"

OPENROUTER_DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning:free"
XAI_DEFAULT_MODEL = "grok-4"
OPENAI_DEFAULT_MODEL = "gpt-4.1-mini"
NVIDIA_DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"


class Role(StrEnum):
    """Agent roles that each get their own model setting."""

    INTAKE = "intake"
    SUPERVISOR = "supervisor"
    EVIDENCE = "evidence"
    ADJUDICATOR = "adjudicator"
    ACTION = "action"
    DETECTOR = "detector"
    # Not part of a case run: checks a filed ticket is clear, then fixes it in a sandbox.
    FIXER = "fixer"


# The roles a case run uses, recorded with each evaluation.
RUN_ROLES = tuple(role for role in Role if role is not Role.FIXER)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # Empty = auto-detect from whichever provider key is set.
    llm_base_url: str = ""
    openrouter_api_key: SecretStr = SecretStr("")
    # xAI Grok. Accept XAI_API_KEY or GROK_API_KEY.
    xai_api_key: SecretStr = Field(
        default_factory=lambda: SecretStr(""),
        validation_alias=AliasChoices("XAI_API_KEY", "GROK_API_KEY", "xai_api_key", "grok_api_key"),
    )
    openai_api_key: SecretStr = SecretStr("")
    # NVIDIA API catalog (build.nvidia.com). NVIDIA_MODEL overrides its default model.
    nvidia_api_key: SecretStr = SecretStr("")
    nvidia_model: str = ""

    # Empty = provider default (OpenRouter free model, grok-4, or gpt-4.1-mini).
    kangaroo_model_default: str = ""
    kangaroo_model_intake: str = ""
    kangaroo_model_supervisor: str = ""
    kangaroo_model_evidence: str = ""
    kangaroo_model_adjudicator: str = ""
    kangaroo_model_action: str = ""
    kangaroo_model_detector: str = ""
    kangaroo_model_fixer: str = ""

    # Sent as `reasoning_effort` when set. "none" turns off thinking on models that think
    # by default (e.g. Qwen 3.5 on Ollama), which otherwise makes each call take minutes.
    llm_reasoning_effort: str = ""

    # Shared across roles; OpenRouter's free tier allows about 20 requests a minute.
    llm_requests_per_minute: float = 16

    # Workers AI: precedent embeddings, and the Clef-flash decision model
    # (kangaroo.ai.decision_model).
    cloudflare_account_id: str = ""
    cloudflare_api_token: SecretStr = SecretStr("")
    kangaroo_embedding_model: str = "@cf/baai/bge-base-en-v1.5"
    # Past decisions given to the adjudicator for each case.
    kangaroo_precedent_count: int = 3

    database_url: SecretStr = SecretStr("")

    kangaroo_access_token: SecretStr = SecretStr("")

    # Voice approvals (kangaroo.voice). Both must be set, or voice stays off.
    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_agent_id: str = ""

    # Calendar holds (kangaroo.integrations.google_calendar). "simulated" records holds in
    # Kangaroo only; "google" creates them on the host's Google Calendar once it's connected.
    kangaroo_calendar: Literal["simulated", "google"] = "simulated"
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    # Must match a redirect URI on the OAuth client, e.g. the Vite proxy in dev:
    # http://localhost:5173/api/google/callback
    google_redirect_uri: str = "http://localhost:5173/api/google/callback"
    # The narrowest scopes that let the host create events on their own calendar and read
    # busy/free blocks of calendars shared with them.
    google_scopes: str = (
        "openid email https://www.googleapis.com/auth/calendar.events.owned "
        "https://www.googleapis.com/auth/calendar.events.freebusy"
    )
    # Google's sendUpdates for new holds. Policy R3.3 forbids confirmed invitations, so the
    # default sends none; "all" emails attendees an invitation to the tentative hold.
    google_send_updates: Literal["none", "all", "externalOnly"] = "none"
    # Fernet key that encrypts the stored Google refresh token. Generate one with
    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    kangaroo_secret_key: SecretStr = SecretStr("")
    kangaroo_max_concurrent_runs: int = 2

    # Ticket fixes (kangaroo.fixes): an agent clones the repo picked in the profile panel
    # into a sandbox, fixes the ticket and opens a draft PR, as Kangaroo's GitHub App.
    # Off until the app's ID and private key are set.
    github_app_id: str = ""
    # The PEM key GitHub generated for the app ("\n" escapes are fine), or a path to it in
    # GITHUB_APP_PRIVATE_KEY_FILE (e.g. a Render secret file). The file wins if both are set.
    github_app_private_key: SecretStr = SecretStr("")
    github_app_private_key_file: str = ""
    # The app's URL name (github.com/apps/<slug>), for the "Install on GitHub" link.
    github_app_slug: str = ""
    # "daytona" (needs DAYTONA_API_KEY) or "docker" (Docker on this machine).
    kangaroo_sandbox: Literal["daytona", "docker"] = "daytona"
    daytona_api_key: SecretStr = SecretStr("")
    daytona_api_url: str = ""
    daytona_target: str = ""
    # The only hosts a Daytona sandbox may reach: the repo and package registries.
    # Set it empty to leave the sandbox's network as your Daytona plan allows. Tier 1/2 plans
    # refuse an allow list; the sandbox is then created without it (GitHub and PyPI stay open).
    kangaroo_sandbox_domains: str = (
        "github.com,codeload.github.com,objects.githubusercontent.com,"
        "pypi.org,files.pythonhosted.org,registry.npmjs.org"
    )
    # Docker only: the image needs git (python:3.12-slim has none).
    kangaroo_sandbox_image: str = "python:3.12"
    kangaroo_fix_timeout_minutes: int = 20
    kangaroo_max_concurrent_fixes: int = 1
    kangaroo_log_level: str = "INFO"

    def _secret(self, value: SecretStr) -> str:
        return value.get_secret_value().strip()

    def _has(self, value: SecretStr) -> bool:
        return bool(self._secret(value))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def llm_provider(self) -> str:
        """Which OpenAI-compatible provider to call: openrouter, xai, openai, nvidia, or custom."""
        url = self.llm_base_url.strip()
        if url:
            lowered = url.lower()
            if "openrouter.ai" in lowered:
                return "openrouter"
            if "x.ai" in lowered:
                return "xai"
            if "openai.com" in lowered:
                return "openai"
            if "nvidia.com" in lowered:
                return "nvidia"
            return "custom"

        # Prefer the key that is actually set. OpenRouter first for backward compatibility
        # when several keys are present.
        if self._has(self.openrouter_api_key):
            return "openrouter"
        if self._has(self.xai_api_key):
            return "xai"
        if self._has(self.openai_api_key):
            return "openai"
        if self._has(self.nvidia_api_key):
            return "nvidia"
        return "openrouter"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def effective_llm_base_url(self) -> str:
        """Base URL for chat completions: explicit LLM_BASE_URL, else provider default."""
        if self.llm_base_url.strip():
            return self.llm_base_url.strip()
        return {
            "openrouter": OPENROUTER_BASE_URL,
            "xai": XAI_BASE_URL,
            "openai": OPENAI_BASE_URL,
            "nvidia": NVIDIA_BASE_URL,
        }.get(self.llm_provider, OPENROUTER_BASE_URL)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def llm_api_key(self) -> SecretStr:
        """API key matching the resolved provider (falls back across set keys)."""
        by_provider = {
            "openrouter": self.openrouter_api_key,
            "xai": self.xai_api_key,
            "openai": self.openai_api_key,
            "nvidia": self.nvidia_api_key,
        }
        primary = by_provider.get(self.llm_provider)
        if primary is not None and self._has(primary):
            return primary

        keys = (self.openrouter_api_key, self.xai_api_key, self.openai_api_key, self.nvidia_api_key)
        for key in keys:
            if self._has(key):
                return key

        return SecretStr("")

    @property
    def provider_default_model(self) -> str:
        return {
            "openrouter": OPENROUTER_DEFAULT_MODEL,
            "xai": XAI_DEFAULT_MODEL,
            "openai": OPENAI_DEFAULT_MODEL,
            "nvidia": self.nvidia_model.strip() or NVIDIA_DEFAULT_MODEL,
        }.get(self.llm_provider, OPENROUTER_DEFAULT_MODEL)

    def model_for(self, role: Role) -> str:
        """The model ID for a role, falling back to the default for the active provider."""
        per_role = {
            Role.INTAKE: self.kangaroo_model_intake,
            Role.SUPERVISOR: self.kangaroo_model_supervisor,
            Role.EVIDENCE: self.kangaroo_model_evidence,
            Role.ADJUDICATOR: self.kangaroo_model_adjudicator,
            Role.ACTION: self.kangaroo_model_action,
            Role.DETECTOR: self.kangaroo_model_detector,
            Role.FIXER: self.kangaroo_model_fixer,
        }
        if chosen := per_role[role].strip():
            return chosen

        default = self.kangaroo_model_default.strip()
        if not default:
            return self.provider_default_model

        # Baked-in OpenRouter free default is wrong on xAI/OpenAI — swap it.
        if default == OPENROUTER_DEFAULT_MODEL and self.llm_provider in {"xai", "openai", "nvidia"}:
            return self.provider_default_model

        return default

    @property
    def github_app_key(self) -> str:
        """The GitHub App's PEM private key, or blank if it isn't set or can't be read."""
        if path := self.github_app_private_key_file.strip():
            try:
                return Path(path).expanduser().read_text().strip()
            except OSError:
                return ""

        return self._secret(self.github_app_private_key).replace("\\n", "\n")

    @property
    def fixes_missing(self) -> list[str]:
        """Settings ticket fixes still need; empty when the fixer can run."""
        missing = [] if self.github_app_id.strip() else ["GITHUB_APP_ID"]

        if not self.github_app_key:
            missing.append("GITHUB_APP_PRIVATE_KEY")

        if self.kangaroo_sandbox == "daytona" and not self._has(self.daytona_api_key):
            missing.append("DAYTONA_API_KEY")

        return missing

    @property
    def async_database_url(self) -> str:
        """DATABASE_URL rewritten for SQLAlchemy's async psycopg driver."""
        url = self.database_url.get_secret_value()

        for prefix in ("postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url.removeprefix(prefix)

        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()


# Libraries that log every request at INFO.
QUIET_LOGGERS = ("httpx", "httpcore", "openai")


def setup_logging(level: str = "INFO") -> None:
    """Send all logging through Rich. Safe to call more than once."""
    handler = RichHandler(
        console=Console(stderr=True),
        rich_tracebacks=True,
        markup=False,  # log messages carry case text, which may contain [brackets]
        show_path=False,
    )
    handler.setFormatter(logging.Formatter("%(name)s  %(message)s", datefmt="[%X]"))

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())

    # uvicorn installs its own handlers; route its loggers through ours instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True

    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
