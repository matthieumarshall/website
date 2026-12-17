"""Application factory: ``uvicorn website.main:app``."""

import logging
import mimetypes
from collections.abc import AsyncIterator, Callable
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
)

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from website.config import Settings
from website.db import connect, run_migrations
from website.services.health import HealthSampler
from website.services.log_feed import install_log_capture
from website.services.standardise_followup import complete_standardisation
from website.web.api.middleware import ApiMiddleware
from website.web.handlers import register_exception_handlers
from website.web.middleware import SecurityHeadersMiddleware
from website.web.rate_limit import limiter
from website.web.rendering import Renderer
from website.web.routes import ROUTERS
from website.web.stored_files import StoredFiles

# Serve .js/.css with correct MIME types regardless of the OS registry: on
# Windows, mimetypes can return text/plain for .js and browsers refuse it.
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")

_logger = logging.getLogger(__name__)


def _lifespan(
    settings: Settings,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        con = connect(settings.database_path)
        run_migrations(con, settings.migrations_dir)
        complete_standardisation(con)
        app.state.db = con
        sampler = HealthSampler(con, settings)
        app.state.health_sampler = sampler
        sampler.start()
        _logger.info("Website application started")
        try:
            yield
        finally:
            _logger.info("Website application stopping")
            sampler.stop()
            con.close()

    return lifespan


def _mount_static_files(app: FastAPI, settings: Settings) -> None:
    # StaticFiles requires its directory to exist when mounted, which is
    # before the lifespan handler runs.
    for directory in settings.data_directories():
        directory.mkdir(parents=True, exist_ok=True)
    # Documents under /uploads and /fixture-docs may be stored gzipped.
    app.mount(
        "/uploads", StoredFiles(directory=str(settings.uploads_dir)), name="uploads"
    )
    app.mount(
        "/fixture-maps",
        StaticFiles(directory=str(settings.fixture_maps_dir)),
        name="fixture-maps",
    )
    app.mount(
        "/fixture-docs",
        StoredFiles(directory=str(settings.fixture_docs_dir)),
        name="fixture-docs",
    )
    app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the website application."""
    settings = settings or Settings.from_env()
    app = FastAPI(lifespan=_lifespan(settings), openapi_url=None)
    app.state.settings = settings
    app.state.log_buffer = install_log_capture()
    app.state.renderer = Renderer(
        settings.templates_dir, settings.stripe_publishable_key
    )
    limiter.enabled = not settings.is_testing
    app.state.limiter = limiter

    register_exception_handlers(app)
    app.add_middleware(ApiMiddleware, settings=settings)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        https_only=settings.is_production,
        same_site="lax",
    )
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.is_production)
    _mount_static_files(app, settings)
    for router in ROUTERS:
        app.include_router(router)
    return app


app = create_app()
