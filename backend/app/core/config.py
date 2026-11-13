from pathlib import Path
from typing import Annotated

from pydantic import Field, PositiveInt, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DOTENV_PATH = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    app_name: str = "Sentinel"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://sentinel:change-me-local-only@localhost:5432/sentinel"
    outbox_max_attempts: PositiveInt
    ingestion_max_events: Annotated[PositiveInt, Field(le=100)] = 100
    ingestion_max_event_bytes: Annotated[PositiveInt, Field(le=256 * 1024)] = 256 * 1024
    ingestion_max_payload_bytes: Annotated[PositiveInt, Field(le=256 * 1024)] = 256 * 1024
    ingestion_max_body_bytes: Annotated[PositiveInt, Field(le=1024 * 1024)] = 1024 * 1024

    @field_validator("outbox_max_attempts", mode="before")
    @classmethod
    def integer_attempts(cls, value: object) -> object:
        # Environment values are strings; do not silently coerce booleans/floats.
        if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdecimal()):
            return value
        raise ValueError("OUTBOX_MAX_ATTEMPTS must be a positive integer")

    model_config = SettingsConfigDict(
        env_file=DOTENV_PATH, env_file_encoding="utf-8", extra="ignore"
    )


settings = Settings()
