from contextlib import asynccontextmanager
from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from app.api.v1.router import api_router

from app.core.config import settings
from app.core.database import engine
from app.core.redis import close_redis, get_redis



@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: verify RS256 keys are readable
    _ = settings.jwt_private_key
    _ = settings.jwt_public_key
    yield
    # Shutdown: cleanly release pools
    await close_redis()
    await engine.dispose()



app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    lifespan=lifespan,
)

app.add_middleware(
    
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.API_V1_PREFIX)

@app.get("/health/live", tags=["Health"])
async def liveness_probe():
    return {"status": "alive", "service": settings.APP_NAME}


@app.get("/health/ready", tags=["Health"])
async def readiness_probe():
    checks = {"postgres_pgbouncer": "down", "redis": "down"}

    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["postgres_pgbouncer"] = "ok"
    except Exception as exc:
        checks["postgres_pgbouncer"] = f"error: {type(exc).__name__}"

    try:
        redis = get_redis()
        if await redis.ping():
            checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {type(exc).__name__}"

    is_ready = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "ready" if is_ready else "degraded", "checks": checks},
    )