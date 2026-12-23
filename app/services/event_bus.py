import json
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis

from app.schemas.ws import WsEvent


def run_channel(run_id: int) -> str:
    return f"run:{run_id}:events"


def run_sequence_key(run_id: int) -> str:
    return f"run:{run_id}:seq"


def cancel_key(run_id: int) -> str:
    return f"run:{run_id}:cancel"


class EventBus:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def publish(self, run_id: int, event_type: str, data: dict[str, Any]) -> WsEvent:
        seq = int(await self.redis.incr(run_sequence_key(run_id)))
        event = WsEvent(
            seq=seq,
            type=event_type,
            run_id=run_id,
            data=data,
            ts=datetime.now(UTC).isoformat(),
        )
        await self.redis.publish(
            run_channel(run_id),
            json.dumps(event.model_dump(), ensure_ascii=False, default=str),
        )
        return event
