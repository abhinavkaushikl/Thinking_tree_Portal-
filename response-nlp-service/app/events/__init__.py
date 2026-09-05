"""Event delivery.

    generations INSERT
      -> trigger writes outbox_events row (same transaction)
      -> EventConsumer polls, claims, dispatches
      -> ResponseCreatedHandler -> process_generation(generation_id)

Every generation, at every depth, with no branch on parentage.
"""

from app.events.consumer import ConsumerStats, EventConsumer, build_consumer
from app.events.handlers import (
    RESPONSE_CREATED,
    EventHandler,
    ResponseCreatedHandler,
    build_handlers,
)

__all__ = [
    "RESPONSE_CREATED",
    "ConsumerStats",
    "EventConsumer",
    "EventHandler",
    "ResponseCreatedHandler",
    "build_consumer",
    "build_handlers",
]
