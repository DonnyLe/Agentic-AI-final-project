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
      +-- model_for(Role)           KANGAROO_MODEL_<ROLE>, else kangaroo_model_default
      +-- async_database_url        DATABASE_URL rewritten for psycopg

    consumers: [ai/llm.py] OpenAICompatibleModels reads llm_base_url, openrouter_api_key,
               llm_requests_per_minute and model_for();
               [app.py, seed.py] pass async_database_url to make_engine() [db/postgres.py]
"""

import logging
import os
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from rich.console import Console
from rich.logging import RichHandler

APP_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = APP_DIR.parent
DATA_DIR = REPO_DIR / "data"
ENV_FILE = APP_DIR / (".env.prod" if os.environ.get("KANGAROO_ENV") == "prod" else ".env")


class Role(StrEnum):
    """Agent roles that each get their own model setting."""

    INTAKE = "intake"
    SUPERVISOR = "supervisor"
    EVIDENCE = "evidence"
    ADJUDICATOR = "adjudicator"
    ACTION = "action"
    DETECTOR = "detector"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    llm_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_api_key: SecretStr = SecretStr("")

    kangaroo_model_default: str = "nvidia/nemotron-3.5-lightning:free"
    kangaroo_model_intake: str = ""
    kangaroo_model_supervisor: str = ""
    kangaroo_model_evidence: str = ""
    kangaroo_model_adjudicator: str = ""
    kangaroo_model_action: str = ""
    kangaroo_model_detector: str = ""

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
    kangaroo_log_level: str = "INFO"

    def model_for(self, role: Role) -> str:
        """The model ID for a role, falling back to the default."""
        per_role = {
            Role.INTAKE: self.kangaroo_model_intake,
            Role.SUPERVISOR: self.kangaroo_model_supervisor,
            Role.EVIDENCE: self.kangaroo_model_evidence,
            Role.ADJUDICATOR: self.kangaroo_model_adjudicator,
            Role.ACTION: self.kangaroo_model_action,
            Role.DETECTOR: self.kangaroo_model_detector,
        }

        return per_role[role].strip() or self.kangaroo_model_default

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
