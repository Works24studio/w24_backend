import json
from uuid import UUID
from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import get_redis
from app.core.security import decode_access_token
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.messaging.schemas import (
    MessageResponse,
    NotificationListResponse,
    SendMessageRequest,
    ThreadCreateRequest,
    ThreadResponse,
)
from app.modules.messaging.service import MessagingService
from app.modules.messaging.ws_manager import ws_manager

router = APIRouter(prefix="/messaging", tags=["Real-Time Deal Rooms & Notifications"])


@router.websocket("/ws")
async def messaging_websocket(
    websocket: WebSocket,
    token: str = Query(...),
    redis: Redis = Depends(get_redis),
):
    try:
        payload = decode_access_token(token)
        user_id = UUID(payload["sub"])
        session_id = payload["sid"]
    except Exception:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    # Verify active Redis session
    if not await redis.exists(f"sess:{user_id}:{session_id}"):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await ws_manager.connect(user_id, websocket, redis)
    try:
        while True:
            raw = await websocket.receive_text()
            # Keep online presence TTL refreshed on ping/typing events
            await redis.setex(f"ws:online:{user_id}", 120, "1")
            try:
                data = json.loads(raw)
                if data.get("type") == "ping":
                    await websocket.send_text(json.dumps({"event": "pong"}))
                elif data.get("type") == "typing" and data.get("recipient_user_id"):
                    await ws_manager.publish_to_user(
                        UUID(data["recipient_user_id"]),
                        {
                            "event": "typing",
                            "thread_id": data.get("thread_id"),
                            "sender_user_id": str(user_id),
                        },
                        redis,
                    )
            except Exception:
                pass
    except WebSocketDisconnect:
        ws_manager.disconnect(user_id, websocket)


@router.post("/threads", response_model=ThreadResponse, status_code=status.HTTP_201_CREATED)
async def create_or_open_thread(
    payload: ThreadCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = MessagingService(db, redis)
    return await service.create_or_get_thread(current_user, payload)


@router.get("/threads", response_model=list[ThreadResponse])
async def list_my_threads(
    limit: int = Query(default=25, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = MessagingService(db, redis)
    return await service.list_my_threads(current_user, limit=limit, offset=offset)


@router.get("/threads/{thread_id}/messages", response_model=list[MessageResponse])
async def get_thread_messages(
    thread_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = MessagingService(db, redis)
    return await service.get_thread_messages(thread_id, current_user, limit=limit, offset=offset)


@router.post("/threads/{thread_id}/messages", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def send_thread_message(
    thread_id: UUID,
    payload: SendMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = MessagingService(db, redis)
    return await service.send_message(thread_id, current_user, payload)


@router.get("/notifications", response_model=NotificationListResponse)
async def get_my_notifications(
    limit: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = MessagingService(db, redis)
    return await service.list_notifications(current_user, limit=limit)


@router.patch("/notifications/read-all")
async def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = MessagingService(db, redis)
    return await service.mark_all_notifications_read(current_user)