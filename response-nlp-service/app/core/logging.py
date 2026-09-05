"""Structured logging.

Every log line is a JSON object carrying the request id of the request that
produced it. The correlation id lives in a ``ContextVar``, so it propagates
through ``await`` boundaries without being threaded through every function
signature — the reason this is a filter rather than an argument.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings

# Set by RequestContextMiddleware; read by the log filter below.
request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

# Attributes LogRecord always carries. Anything outside this set was passed by
# the caller as `extra=` and belongs in the JSON payload.
_RESERVED = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__
) | {"message", "asctime", "taskName"}


def new_request_id() -> str:
    return uuid.uuid4().hex


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get()
        return True


class JsonFormatter(logging.Formatter):
    """Minimal JSON formatter.

    Hand-rolled rather than pulled from a library: the output shape is a
    contract with the log aggregator, and it is a dozen lines.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service": settings.service_name,
            "environment": settings.environment,
        }

        if rid := getattr(record, "request_id", None):
            payload["request_id"] = rid

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        for key, value in record.__dict__.items():
            if key not in _RESERVED and key != "request_id":
                payload[key] = value

        return json.dumps(payload, default=str, separators=(",", ":"))


class ConsoleFormatter(logging.Formatter):
    """Human-readable local format."""

    def format(self, record: logging.LogRecord) -> str:
        rid = getattr(record, "request_id", None)
        prefix = f"[{rid[:8]}] " if rid else ""
        base = (
            f"{datetime.fromtimestamp(record.created).strftime('%H:%M:%S')} "
            f"{record.levelname:<8} {prefix}{record.name} :: {record.getMessage()}"
        )
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


def configure_logging() -> None:
    """Install handlers on the root logger. Idempotent."""
    formatter: logging.Formatter = (
        JsonFormatter() if settings.log_format == "json" else ConsoleFormatter()
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    handler.addFilter(RequestIdFilter())

    root = logging.getLogger()
    for existing in root.handlers[:]:
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(settings.log_level)

    # uvicorn installs its own handlers; drop them so every line goes through
    # ours and stays parseable. Access logs are disabled because
    # RequestContextMiddleware already emits a richer, correlated equivalent.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True

    # SQLAlchemy echo is controlled by db_echo, not by the root level.
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.db_echo else logging.WARNING
    )


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def safe_extra(**fields: Any) -> dict[str, Any]:
    """Build an ``extra`` dict that cannot collide with LogRecord internals.

    ``logging.Logger.makeRecord`` raises KeyError — it does not warn or drop —
    when ``extra`` carries a key that already exists on a LogRecord. So an
    innocuous-looking ``extra={"name": ...}`` or ``{"created": ...}`` turns a
    log statement into a crash, at the exact moment you most want the log.

    Colliding keys are prefixed rather than dropped, so the value still reaches
    the log instead of disappearing silently.
    """
    return {(f"ctx_{k}" if k in _RESERVED else k): v for k, v in fields.items()}
