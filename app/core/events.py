from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.core.logging import emit_log

EventHandler = Callable[["DomainEvent"], Awaitable[None]]


@dataclass(frozen=True)
class DomainEvent:
    """Decoupled event contract between modules (ready to swap to a message broker later)."""

    name: str
    tenant_id: str | None
    payload: dict[str, Any]
    actor_user_id: str | None = None
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class EventBus:
    """Lightweight in-process event bus keeping modules decoupled in the Free Tier MVP."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        self._handlers[event_name].append(handler)

    async def publish(self, event: DomainEvent) -> None:
        handlers = self._handlers.get(event.name, [])
        emit_log(
            "domain.event",
            category="domain",
            event_name=event.name,
            event_tenant_id=event.tenant_id,
            actor_user_id=event.actor_user_id,
            handlers_count=len(handlers),
        )
        for handler in handlers:
            await handler(event)


event_bus = EventBus()
