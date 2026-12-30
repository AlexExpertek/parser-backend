import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from redis.asyncio import Redis

from app.core.config import Settings, get_settings
from app.core.security import decode_access_token
from app.db.session import get_session_factory
from app.repositories.logs import LogRepository
from app.repositories.runs import RunRepository
from app.services.auth_service import AuthService
from app.services.event_bus import cancel_key, run_channel
from app.ws.protocol import build_snapshot

logger = logging.getLogger(__name__)
router = APIRouter()


def _extract_token(websocket: WebSocket, token: str | None) -> str | None:
    if token:
        return token
    header = websocket.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


async def _authenticate(token: str | None, settings: Settings) -> bool:
    if not token:
        return False
    username = decode_access_token(token, settings)
    if not username:
        return False
    async with get_session_factory()() as session:
        user = await AuthService(session).get_user(username)
        return bool(user and user.is_active)


async def _forward_events(
    websocket: WebSocket,
    pubsub: Any,
    send_lock: asyncio.Lock,
) -> None:
    while True:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
        if message is None:
            continue
        if message.get("type") != "message":
            continue
        data = message.get("data")
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        try:
            async with send_lock:
                await websocket.send_text(str(data))
        except Exception:
            break


async def _handle_commands(
    websocket: WebSocket,
    run_id: int,
    redis: Redis,
    send_lock: asyncio.Lock,
) -> None:
    while True:
        try:
            payload = await websocket.receive_json()
        except WebSocketDisconnect:
            break
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        action = payload.get("action") or payload.get("type")
        if action != "cancel":
            continue
        async with get_session_factory()() as session:
            run, accepted = await RunRepository(session).request_cancel(run_id)
        if run is None:
            continue
        if accepted:
            await redis.set(cancel_key(run_id), "1", ex=86400)
        try:
            async with send_lock:
                await websocket.send_json(
                    {
                        "type": "command",
                        "run_id": run_id,
                        "data": {
                            "action": "cancel",
                            "status": "accepted" if accepted else "rejected",
                        },
                    }
                )
        except Exception:
            break


@router.websocket("/ws/runs/{run_id}")
async def run_websocket(
    websocket: WebSocket,
    run_id: int,
    token: str | None = Query(default=None),
) -> None:
    settings = get_settings()
    await websocket.accept()

    effective_token = _extract_token(websocket, token)
    if not await _authenticate(effective_token, settings):
        await websocket.send_json(
            {"type": "error", "run_id": run_id, "data": {"message": "Unauthorized"}}
        )
        await websocket.close(code=4401)
        return

    async with get_session_factory()() as session:
        run = await RunRepository(session).get(run_id)
        if run is None:
            await websocket.send_json(
                {"type": "error", "run_id": run_id, "data": {"message": "Run not found"}}
            )
            await websocket.close(code=4404)
            return
        logs = await LogRepository(session).list_by_run(run_id, limit=200)
        snapshot = build_snapshot(run, logs)

    redis: Redis = websocket.app.state.redis
    pubsub = redis.pubsub()
    await pubsub.subscribe(run_channel(run_id))
    send_lock = asyncio.Lock()
    try:
        await websocket.send_json(snapshot)
        forward_task = asyncio.create_task(_forward_events(websocket, pubsub, send_lock))
        receive_task = asyncio.create_task(_handle_commands(websocket, run_id, redis, send_lock))
        done, pending = await asyncio.wait(
            {forward_task, receive_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            exc = task.exception()
            if exc and not isinstance(exc, WebSocketDisconnect):
                logger.debug("WebSocket task finished with error: %s", exc)
    except WebSocketDisconnect:
        pass
    finally:
        try:
            await pubsub.unsubscribe(run_channel(run_id))
            await pubsub.aclose()
        except Exception:
            logger.debug("Failed to close pubsub for run %s", run_id)
