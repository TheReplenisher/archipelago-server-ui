import asyncio
import functools
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from apsui import __version__, audit, backups, body_limits, migrate
from apsui.admin_auth import LoginLimiter
from apsui.api import router as api_router
from apsui.apworlds import finish_apworld
from apsui.config import Settings, get_settings
from apsui.db import make_engine, make_sessionmaker
from apsui.generation import finish_generation
from apsui.jobs import JobQueue
from apsui.keeper import Keeper
from apsui.player_uploads import UploadLimiter
from apsui.recovery import recover
from apsui.same_origin import SameOriginGuard
from apsui.slots import SlotViews
from apsui.spa import SPAStaticFiles
from apsui.uploads import finish_yaml

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.game_dir.mkdir(parents=True, exist_ok=True)
        engine = make_engine(settings.database_url)
        migrate.upgrade(engine)
        app.state.engine = engine
        app.state.sessionmaker = sessionmaker = make_sessionmaker(engine)
        jobs = JobQueue(settings.resolved_jobs_dir)
        jobs.ensure()
        jobs.on_finished["validate-yaml"] = functools.partial(finish_yaml, settings=settings)
        jobs.on_finished["test-apworld"] = functools.partial(finish_apworld, settings=settings)
        jobs.on_finished["generate"] = functools.partial(finish_generation, settings=settings)
        app.state.jobs = jobs
        backups.clean_up(settings)
        with sessionmaker() as session:
            recover(session, jobs, settings)

        async def collect_jobs() -> None:
            def collect_once() -> None:
                if app.state.maintenance:  # a restore is replacing the database (#38)
                    return
                with sessionmaker() as session:
                    jobs.collect(session)

            while True:
                try:
                    await asyncio.to_thread(collect_once)
                except Exception:
                    log.exception("collecting worker jobs failed")
                await asyncio.sleep(settings.job_poll_interval)

        async def keep_hosted() -> None:
            while True:
                if not app.state.maintenance:
                    try:
                        await app.state.keeper.check(sessionmaker, settings)
                    except Exception:
                        log.exception("checking on the server failed")
                await asyncio.sleep(settings.keeper_interval)

        collector = asyncio.create_task(collect_jobs())
        keeper = asyncio.create_task(keep_hosted())
        app.state.slot_views = slot_views = SlotViews(settings)
        try:
            yield
        finally:
            collector.cancel()
            keeper.cancel()
            await slot_views.close()
            engine.dispose()

    app = FastAPI(title="Archipelago Server UI", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.admin_logins = LoginLimiter()
    app.state.player_uploads = UploadLimiter()
    app.state.maintenance = False
    app.state.backup_run = backups.Run()
    app.state.keeper = Keeper()

    @app.middleware("http")
    async def maintenance(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """While a restore replaces the data, the API answers 503 (#38). An oversized body
        is refused before it is read."""
        path = request.url.path
        if app.state.maintenance and path.startswith("/api/") and path != "/api/health":
            detail = {"code": "restoring", "message": "A backup is being restored"}
            return JSONResponse({"detail": detail}, status_code=503)
        if path.startswith("/api/") and (refused := body_limits.refusal(path, request.headers)):
            status, code, message = refused
            return JSONResponse({"detail": {"code": code, "message": message}}, status_code=status)
        return await call_next(request)

    app.middleware("http")(audit.middleware)
    app.add_middleware(SameOriginGuard, allowed_hosts=settings.allowed_hosts)
    app.include_router(api_router)

    static_dir = settings.resolved_static_dir
    if static_dir is None:
        log.warning("Frontend not built; serving the API only. Run `npm run build` in frontend/.")
    else:
        app.mount("/", SPAStaticFiles(directory=static_dir), name="frontend")

    return app
