"""FastAPI application: JSON API under /api, plus the built React app.

Architecture
------------
    module import --> setup_logging() [config.py], then app = create_app()

    create_app()
      +--> FastAPI(lifespan=_lifespan(services, settings))
      +--> app.state.access_token, app.state.voice = VoiceConfig.from_settings() [voice.py]
      +--> _add_docs()          GET /docs  (Scalar API reference)
      +--> health()             GET /api/health
      +--> include_router()     cases, runs, policy, voice, meetings, google, fixes  [api/routes/*]
      |                         under /api, each guarded by require_token() [api/middlewares]
      +--> _mount_frontend()    /assets + GET /{path} spa() --> frontend/dist/index.html

    lifespan() startup: app.state.services = injected Services or production_services()
        production_services()
          +--> load_policy()                        [policy.py]
          +--> OpenAICompatibleModels(settings)     [ai/llm.py]
          +--> PostgresRepository(make_engine())    [db/postgres.py] --> [Postgres]
          +--> CloudflareEmbedder.from_settings()   [ai/embeddings.py] (None: no precedents)
          +--> PrecedentIndex(embedder, repo)       [ai/precedents.py]
          +--> RunService(repo, build_graph(models, policy, precedents), ...)  [ai/agents]
          +--> FixService(repo, models, settings)   [fixes/service.py]
          +--> GoogleCalendar(settings, repo)       [integrations/] (KANGAROO_CALENDAR=google)
          +--> ReviewService(repo, policy, calendar, on_ticket=fixes.ticket_filed)  [review.py]
          +--> MeetingService(repo, runs, models)   [live/meetings.py]
          +--> Services(...)                        [api/services.py]
    lifespan() startup also: fixes.recover() (jobs a restart cut off --> failed)
    lifespan() shutdown: meetings.shutdown() --> fixes.shutdown() --> runs.wait_all()
                         --> repo.close()
"""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from scalar_fastapi import AgentScalarConfig, get_scalar_api_reference

from kangaroo.ai.agents.graph import build_graph
from kangaroo.ai.agents.runner import RunService
from kangaroo.ai.embeddings import CloudflareEmbedder
from kangaroo.ai.llm import OpenAICompatibleModels
from kangaroo.ai.precedents import PrecedentIndex
from kangaroo.api.middlewares.auth import require_token
from kangaroo.api.routes import cases, fixes, google, meetings, policy, runs, voice
from kangaroo.api.schemas import Health
from kangaroo.api.services import Services
from kangaroo.config import REPO_DIR, Settings, get_settings, setup_logging
from kangaroo.db.postgres import PostgresRepository, make_engine
from kangaroo.fixes.service import FixService
from kangaroo.integrations.google_calendar import GoogleCalendar
from kangaroo.live.meetings import MeetingService
from kangaroo.policy import load_policy
from kangaroo.review import ReviewService
from kangaroo.voice import VoiceConfig

FRONTEND_DIST = REPO_DIR / "frontend" / "dist"

logger = logging.getLogger(__name__)


def production_services(settings: Settings) -> Services:
    loaded_policy = load_policy()
    models = OpenAICompatibleModels(settings)
    repo = PostgresRepository(make_engine(settings.async_database_url))
    embedder = CloudflareEmbedder.from_settings(settings)

    if embedder is None:
        logger.warning("CLOUDFLARE_* not set: runs will decide without precedents")

    precedents = PrecedentIndex(embedder, repo, settings.kangaroo_precedent_count)
    calendar = GoogleCalendar(settings, repo) if settings.kangaroo_calendar == "google" else None
    run_service = RunService(
        repo,
        build_graph(models, loaded_policy, precedents, calendar=calendar),
        loaded_policy,
        models.model_names(),
        settings.kangaroo_max_concurrent_runs,
        precedents,
    )

    fix_service = FixService(repo, models, settings)

    if fix_service.missing:
        logger.warning(
            "ticket fixes off until %s set: filed tickets will be skipped",
            ", ".join(fix_service.missing),
        )

    return Services(
        repo=repo,
        runs=run_service,
        policy=loaded_policy,
        reviews=ReviewService(repo, loaded_policy, calendar, on_ticket=fix_service.ticket_filed),
        meetings=MeetingService(repo, run_service, models, live_calendar=calendar is not None),
        calendar=calendar,
        fixes=fix_service,
    )


def _lifespan(services: Services | None, settings: Settings):
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        app.state.services = services or production_services(settings)
        svc = app.state.services

        if svc.fixes:
            await svc.fixes.recover()

        logger.info(
            "started: policy %s, models %s, %d concurrent runs, access token %s, calendar %s",
            svc.policy.version,
            svc.runs.model_names,
            svc.runs.max_concurrent,
            "on" if app.state.access_token else "off",
            "google" if svc.calendar else "simulated",
        )
        yield
        logger.info("shutting down, waiting for runs in progress")
        await app.state.services.meetings.shutdown()

        if app.state.services.fixes:
            await app.state.services.fixes.shutdown()

        await app.state.services.runs.wait_all()
        await app.state.services.repo.close()

    return lifespan


def _add_docs(app: FastAPI) -> None:
    @app.get("/docs", include_in_schema=False)
    async def docs() -> HTMLResponse:
        return get_scalar_api_reference(
            openapi_url=app.openapi_url,
            title="Kangaroo API",
            telemetry=False,
            agent=AgentScalarConfig(disabled=True),
        )


def create_app(
    services: Services | None = None,
    settings: Settings | None = None,
    frontend_dist: Path = FRONTEND_DIST,
) -> FastAPI:
    settings = settings or get_settings()
    # docs_url=None replaces FastAPI's Swagger UI with Scalar at /docs.
    app = FastAPI(
        title="Kangaroo",
        version="0.1.0",
        lifespan=_lifespan(services, settings),
        docs_url=None,
        redoc_url=None,
    )
    app.state.access_token = settings.kangaroo_access_token.get_secret_value()
    app.state.voice = VoiceConfig.from_settings(settings)
    # Pending Google sign-in `state` values (one process; they last ten minutes).
    app.state.google_states = {}
    _add_docs(app)

    @app.get("/api/health", tags=["health"])
    async def health() -> Health:
        return Health(ok=True)

    protected = [Depends(require_token)]

    for module in (cases, runs, policy, voice, meetings, google, fixes):
        app.include_router(module.router, prefix="/api", dependencies=protected)

    app.include_router(google.callback_router, prefix="/api")

    _mount_frontend(app, frontend_dist)

    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    """Serve the built React app, falling back to index.html for client routes."""
    root = dist.resolve()
    index = root / "index.html"

    if not index.is_file():
        logger.warning("no built frontend at %s, serving the API only", root)
        return

    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(status.HTTP_404_NOT_FOUND)

        candidate = await anyio.Path(root / path).resolve()

        if path and await candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(Path(candidate))

        return FileResponse(index)


setup_logging(get_settings().kangaroo_log_level)
app = create_app()
