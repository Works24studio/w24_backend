import asyncio
import json
import logging
from uuid import UUID
from fastapi import WebSocket
from redis.asyncio import Redis

logger = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self) -> None:
        self.active_connections: dict[str, set[WebSocket]] = {}
        self.listener_tasks: dict[str, asyncio.Task] = {}

    async def connect(self, user_id: UUID, websocket: WebSocket, redis: Redis) -> None:
        await websocket.accept()
        uid = str(user_id)
        if uid not in self.active_connections:
            self.active_connections[uid] = set()
        self.active_connections[uid].add(websocket)

        # Mark user online in Redis with 120s heartbeat TTL
        await redis.setex(f"ws:online:{uid}", 120, "1")

        # Start single Redis Pub/Sub listener task for this user on this worker
        if uid not in self.listener_tasks or self.listener_tasks[uid].done():
            self.listener_tasks[uid] = asyncio.create_task(
                self._redis_subscriber(uid, redis)
            )

    def disconnect(self, user_id: UUID, websocket: WebSocket) -> None:
        uid = str(user_id)
        conns = self.active_connections.get(uid)
        if conns:
            conns.discard(websocket)
            if not conns:
                self.active_connections.pop(uid, None)
                task = self.listener_tasks.pop(uid, None)
                if task and not task.done():
                    task.cancel()

    async def _redis_subscriber(self, uid: str, redis: Redis) -> None:
        pubsub = redis.pubsub()
        channel = f"ws:user:{uid}"
        await pubsub.subscribe(channel)
        try:
            async for raw_msg in pubsub.listen():
                if raw_msg["type"] != "message":
                    continue
                payload = raw_msg["data"]
                if isinstance(payload, bytes):
                    payload = payload.decode("utf-8")

                dead: list[WebSocket] = []
                for ws in list(self.active_connections.get(uid, set())):
                    try:
                        await ws.send_text(payload)
                    except Exception:
                        dead.append(ws)
                for ws in dead:
                    self.disconnect(UUID(uid), ws)
        except asyncio.CancelledError:
            pass
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.close()

    async def publish_to_user(self, user_id: UUID, event: dict, redis: Redis) -> None:
        channel = f"ws:user:{user_id}"
        await redis.publish(channel, json.dumps(event, default=str))


ws_manager = ConnectionManager()