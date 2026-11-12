from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

DOTENV_PATH = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    app_name: str = "Sentinel"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://sentinel:change-me-local-only@localhost:5432/sentinel"

    model_config = SettingsConfigDict(
        env_file=DOTENV_PATH, env_file_encoding="utf-8", extra="ignore"
    )


settings = Settings()
