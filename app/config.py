"""Application configuration loaded from environment variables and .env."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the User Directory & Profile GraphQL service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    database_url: str = Field(
        ...,
        description="Async SQLAlchemy database URL using the asyncpg driver.",
    )
    sql_echo: bool = Field(
        default=False,
        description="Enable SQLAlchemy SQL query logging.",
    )
    max_page_limit: int = Field(
        default=100,
        ge=1,
        description="Maximum number of records returned by the users query.",
    )


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
