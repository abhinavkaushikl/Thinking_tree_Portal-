"""FastAPI application factory and entrypoint."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.routes import health_router
from app.core.config import settings
from app.core.logging import configure_logging, get_logger, new_request_id, request_id_ctx
from app.db.session import check_database_connection, dispose_engine

logger = get_logger(__name__)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign a request id, log the request, echo the id back.

    An inbound X-Request-ID is honoured so a trace started by an upstream
    gateway or a sibling service stays one trace across hops.
    """

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("X-Request-ID") or new_request_id()
        token = request_id_ctx.set(request_id)
        request.state.request_id = request_id

        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "unhandled exception",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            raise
        finally:
            request_id_ctx.reset(token)

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "request completed",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup and shutdown.

    The database is probed but a failure is NOT fatal. A service that refuses to
    start without its database cannot report *why* it is unhealthy — it just
    crash-loops. Starting up and failing readiness is far easier to diagnose.
    """
    configure_logging()
    logger.info(
        "starting service",
        extra={"service": settings.service_name, "environment": settings.environment},
    )

    if await check_database_connection():
        logger.info("database connection established")
    else:
        logger.error("database unreachable at startup; readiness will report degraded")

    yield

    logger.info("shutting down")
    await dispose_engine()


def create_app() -> FastAPI:
    configure_logging()

    app = FastAPI(
        title="Response NLP Service",
        description=(
            "Extracts explorable concepts from generated LLM responses. "
            "Batch 1: foundation, persistence and health only."
        ),
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if not settings.is_production else [],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Health is intentionally unversioned: probes should not have to be
    # rewritten when the API version changes.
    app.include_router(health_router)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        """Never leak an internal error to the client.

        The detail goes to the log with the request id; the caller gets that id
        and nothing else, which is what makes a support ticket traceable.
        """
        request_id = getattr(request.state, "request_id", None)
        logger.exception("unhandled error", extra={"path": request.url.path})
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": request_id},
        )

    return app


app = create_app()
