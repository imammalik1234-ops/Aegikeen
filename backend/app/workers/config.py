"""Required operational timing policy for the independent worker process."""

from pathlib import Path
from typing import Annotated

from pydantic import Field, PositiveInt, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DOTENV_PATH = Path(__file__).resolve().parents[3] / ".env"


class WorkerSettings(BaseSettings):
    outbox_lease_seconds: PositiveInt
    outbox_retry_base_seconds: PositiveInt
    outbox_retry_cap_seconds: PositiveInt
    outbox_poll_seconds: Annotated[PositiveInt, Field(le=60)]

    @field_validator(
        "outbox_lease_seconds",
        "outbox_retry_base_seconds",
        "outbox_retry_cap_seconds",
        "outbox_poll_seconds",
        mode="before",
    )
    @classmethod
    def integer_interval(cls, value: object) -> object:
        if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdecimal()):
            return value
        raise ValueError("Worker timing settings must be positive integers")

    @model_validator(mode="after")
    def validate_backoff(self) -> "WorkerSettings":
        if self.outbox_retry_cap_seconds < self.outbox_retry_base_seconds:
            raise ValueError("OUTBOX_RETRY_CAP_SECONDS must be at least the base")
        return self

    model_config = SettingsConfigDict(
        env_file=DOTENV_PATH, env_file_encoding="utf-8", extra="ignore"
    )
