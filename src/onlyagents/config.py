from functools import lru_cache

from dotenv import find_dotenv, load_dotenv
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

load_dotenv(find_dotenv(usecwd=True))


class Settings(BaseSettings):
    # Application
    app_name: str = "OnlyAgents"
    environment: str = "development"
    debug: bool = False
    auth_audience: str = "http://127.0.0.1:8000/mcp"

    # Database
    database_url: str
    database_pool_size: int = 5
    database_max_overflow: int = 10

    model_config = SettingsConfigDict(
        extra="ignore",
    )

    @field_validator("auth_audience")
    @classmethod
    def validate_auth_audience(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("auth_audience must be nonempty")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
