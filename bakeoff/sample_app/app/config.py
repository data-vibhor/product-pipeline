"""Application configuration."""
from functools import lru_cache
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    database_url: str = Field(..., alias="DATABASE_URL")
    secret_key: str = Field(..., alias="SECRET_KEY")
    session_cookie_name: str = Field(default="session", alias="SESSION_COOKIE_NAME")
    session_max_age: int = Field(default=2592000, alias="SESSION_MAX_AGE")
    app_host: str = Field(default="0.0.0.0", alias="APP_HOST")
    app_port: int = Field(default=8000, alias="APP_PORT")
    environment: str = Field(default="development", alias="ENVIRONMENT")
    privacy_notice_version: str = Field(default="1.0", alias="PRIVACY_NOTICE_VERSION")

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


settings = get_settings()