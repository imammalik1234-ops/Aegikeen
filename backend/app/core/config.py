from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Sentinel"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://sentinel:change-me-local-only@localhost:5432/sentinel"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
