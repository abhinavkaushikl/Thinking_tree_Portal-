"""
FastAPI Application Factory.

WHY LIFESPAN?
─────────────
Services (Redis, LLM) need to be created ONCE at startup
and cleaned up at shutdown. FastAPI's lifespan context manager
handles this perfectly:

  startup:  Create Redis pool, LLM service, etc.
  running:  Handle thousands of requests using shared services
  shutdown: Close Redis connections cleanly

WHY MIDDLEWARE?
───────────────
Every request passes through middleware BEFORE reaching routes:
  Request → CORS → Error Handler → Route Handler → Response

This is where we add cross-cutting concerns:
- CORS: Allow frontend to call API from different domain
- Error handling: Catch unhandled exceptions, return clean JSON
"""

from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.dependencies import init_services, shutdown_services
from api.auth_routes import router as auth_router
from api.routes import router
from services.session_service import SessionStoreError
from utils.config_loader import load_config
from utils.logger import get_logger

logger = get_logger(__name__)


def _allowed_origins(config: dict) -> list[str]:
    configured = os.getenv("ALLOWED_ORIGINS", "").strip()
    if configured:
        return [origin.strip() for origin in configured.split(",") if origin.strip()]
    return list((config.get("auth") or {}).get("allowed_origins") or [])


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Startup: initialize all services (Redis, LLM, etc.)
    Shutdown: close all connections cleanly

    On Vercel serverless the lifespan may not fire — that is fine because
    every dependency getter calls init_services() lazily.
    """
    logger.info("Starting Think Tree AI...")
    try:
        await init_services()
        logger.info("All services initialized")
    except Exception as e:
        logger.warning("Lifespan init skipped (serverless?): %s", e)
    yield
    logger.info("Shutting down...")
    await shutdown_services()
    logger.info("Shutdown complete")


def create_app() -> FastAPI:
    config = load_config()

    app = FastAPI(
        title=config["app"]["name"],
        version=config["app"]["version"],
        description=config["app"]["description"],
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins(config),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(SessionStoreError)
    async def session_store_handler(request: Request, exc: SessionStoreError):
        # A dead session store is a server-side outage, not a missing session.
        # 503 + an honest message beats the 404 the client used to get.
        logger.error("Session store unavailable on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Session storage is unavailable right now. "
                "Please try again in a moment."
            },
        )

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        logger.error("Unhandled exception: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    @app.get("/")
    async def root():
        return {
            "name": config["app"]["name"],
            "version": config["app"]["version"],
            "docs": "/docs",
            "health": "/api/v1/health",
        }

    app.include_router(router)
    # Auth sits at /api/auth, outside the versioned /api/v1 surface: sign-in is
    # not part of the course API's contract and should not move when that
    # version does.
    app.include_router(auth_router)

    return app
