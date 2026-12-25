"""Settings come from environment variables (see .env.example). Nothing secret lives in the code."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres@localhost:5433/twiggy_dev"
    public_url: str = "http://localhost:8000"

    # Genie works without a key: it falls back to the rule-based planner.
    gemini_api_key: str = ""
    # Tried left to right. Each model has its own free daily quota on the same key.
    gemini_models: str = "gemini-3.5-flash-lite,gemini-3.1-flash-lite"

    @property
    def model_chain(self) -> list[str]:
        return [m.strip() for m in self.gemini_models.split(",") if m.strip()]

    @property
    def is_https(self) -> bool:
        return self.public_url.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
