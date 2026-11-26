from redis.asyncio import ConnectionPool, Redis
from app.core.config import settings

redis_pool = ConnectionPool.from_url(
    settings.REDIS_URL,
    max_connections=100,
    decode_responses=True,
)


def get_redis() -> Redis:
    return Redis(connection_pool=redis_pool)


async def close_redis() -> None:
    await redis_pool.disconnect()