from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    APP_NAME: str = "Works24"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    API_V1_PREFIX: str = "/api/v1"
    ALLOWED_ORIGINS: list[str] = ["http://localhost:3000","http://0.0.0.0:3000", "https://works24.in", "https://works24-temp.vercel.app" ]

    # PostgreSQL & PgBouncer
    DATABASE_URL: str
    DIRECT_DATABASE_URL: str

    # Redis Logical DBs
    REDIS_URL: str
    CELERY_BROKER_URL: str
    CELERY_RESULT_BACKEND: str

    # JWT RS256
    JWT_ALGORITHM: str = "RS256"
    JWT_PRIVATE_KEY_PATH: str = "/workspace/secrets/private.pem"
    JWT_PUBLIC_KEY_PATH: str = "/workspace/secrets/public.pem"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # Email OTP & Rate Limiting
    OTP_EXPIRY_SECONDS: int = 300
    OTP_MAX_PER_EMAIL_10M: int = 3
    OTP_MAX_PER_IP_1H: int = 10
    RATE_LIMIT_DEFAULT_PER_MIN: int = 120

    # Email & Payments
    RESEND_API_KEY: str = ""
    RESEND_FROM_EMAIL: str = "Works24 <no-reply@works24.in>"

    #Superadmin
    SUPERADMIN_EMAIL: str | None = None
    SUPERADMIN_FULL_NAME: str = "Works24 Super Admin"
    SUPERADMIN_PASSWORD:  str | None = None

    @property
    def jwt_private_key(self) -> str:
        return Path(self.JWT_PRIVATE_KEY_PATH).read_text(encoding="utf-8")

    @property
    def jwt_public_key(self) -> str:
        return Path(self.JWT_PUBLIC_KEY_PATH).read_text(encoding="utf-8")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()