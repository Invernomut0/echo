"""FastAPI application server."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

# Load ALL variables from .env into os.environ early, so subprocesses (e.g. MCP
# servers) can inherit them even if they are not declared as Pydantic fields.
from dotenv import load_dotenv
load_dotenv(override=False)  # override=False: real env vars take precedence

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from echo.api.routers import consolidation, identity, interact, memory, mcp as mcp_router, setup, state
from echo.api.routers import curiosity as curiosity_router
from echo.api.routers import wiki as wiki_router
from echo.api.routers import goals as goals_router
from echo.api.routers import cron as cron_router
from echo.api.routers import metrics as metrics_router
from echo.api.routers import calibration as calibration_router
from echo.api.routers import kernel as kernel_router
from echo.api.routers import evolution as evolution_router
from echo.api.routers import gallery as gallery_router
from echo.api.routers import pytools as pytools_router
from echo.api.routers import autonomy as autonomy_router
from echo.api.security import AccessControlMiddleware
from echo.api.schemas import HealthResponse, LLMHealthResponse
from echo import __version__
from echo.core.config import find_unmapped_env_vars, settings
from echo.core.embeddings import embeddings
from echo.core.llm_client import llm
from echo.core.pipeline import pipeline
from echo.core.revision import revision

logging.basicConfig(
    level=settings.log_level,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Application lifecycle
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting PROJECT ECHO cognitive pipeline…")

    unmapped = find_unmapped_env_vars()
    if unmapped:
        logger.warning(
            "%d variable(s) in .env match no setting and are IGNORED: %s",
            len(unmapped),
            ", ".join(unmapped),
        )

    await pipeline.startup()
    from echo.memory.wiki import wiki

    wiki.startup()

    telegram_bridge = None
    if settings.telegram_enabled:
        if settings.telegram_bot_token.strip():
            from echo.integrations.telegram_bot import TelegramBotBridge  # noqa: PLC0415
            from echo.integrations.telegram_send import set_bridge  # noqa: PLC0415

            telegram_bridge = TelegramBotBridge()
            telegram_bridge.start()
            set_bridge(telegram_bridge)
            logger.info("Telegram bridge started (bootstrap running in background)")
        else:
            logger.warning("Telegram is ENABLED in config but TELEGRAM_BOT_TOKEN is empty — bridge NOT started")
    else:
        logger.info("Telegram integration disabled (TELEGRAM_ENABLED=false)")
    app.state.telegram_bridge = telegram_bridge

    yield
    logger.info("Shutting down…")

    bridge = getattr(app.state, "telegram_bridge", None)
    if bridge is not None:
        await bridge.stop()

    await pipeline.shutdown()


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

def create_app() -> FastAPI:
    app = FastAPI(
        title="PROJECT ECHO",
        description="Persistent Self-Modifying Cognitive Architecture",
        version=__version__,
        lifespan=lifespan,
    )

    # Added before CORS so that CORS wraps it: refusals still carry CORS headers and
    # preflight requests, which never have credentials, are answered.
    app.add_middleware(AccessControlMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Routers
    app.include_router(interact.router)
    app.include_router(state.router)
    app.include_router(memory.router)
    app.include_router(identity.router)
    app.include_router(consolidation.router)
    app.include_router(setup.router)
    app.include_router(mcp_router.router)
    app.include_router(curiosity_router.router)
    app.include_router(wiki_router.router)
    app.include_router(goals_router.router)
    app.include_router(cron_router.router)
    app.include_router(metrics_router.router)
    app.include_router(kernel_router.router)
    app.include_router(calibration_router.router)
    app.include_router(evolution_router.router)
    app.include_router(gallery_router.router)
    app.include_router(pytools_router.router)
    app.include_router(autonomy_router.router)

    # Health check
    @app.get("/health", response_model=HealthResponse, tags=["health"])
    async def health() -> HealthResponse:
        # Liveness only: must never touch the network. start.sh polls this, and
        # a provider that hangs used to hang the whole launch with it.
        return HealthResponse(status="ok", version=__version__, revision=revision())

    @app.get("/health/llm", response_model=LLMHealthResponse, tags=["health"])
    async def health_llm() -> LLMHealthResponse:
        return LLMHealthResponse(**await llm.probe(), embeddings=embeddings.status())

    # WebSocket — live event feed
    from fastapi import WebSocket, WebSocketDisconnect
    import json as _json

    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket):
        await websocket.accept()
        from echo.core.event_bus import bus
        try:
            async for event in bus.subscribe():
                await websocket.send_text(
                    _json.dumps({
                        "topic": event.topic.value,
                        "payload": event.payload,
                        "source_agent": event.source_agent,
                        "timestamp": event.timestamp.isoformat(),
                    })
                )
        except WebSocketDisconnect:
            pass

    # Serve frontend static build in production
    frontend_dist = Path(__file__).parent.parent.parent.parent / "frontend" / "dist"
    if frontend_dist.exists():
        app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="static")
        logger.info("Serving frontend from %s", frontend_dist)

    return app


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run(
        "echo.api.server:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
