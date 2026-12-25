"""Settings come from environment variables (see .env.example). Nothing secret lives in the code."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres@localhost:5433/twiggy_dev"
    public_url: str = ""  # only needed when the site is not on Vercel
    vercel_project_production_url: str = ""  # Vercel sets this one: the site's address without https://

    # Genie works without a key: it falls back to the rule-based planner.
    gemini_api_key: str = ""
    # Tried left to right. Each model has its own free daily quota on the same key: about 500 requests for each
    # Gemini and 1,500 for Gemma, which is why it comes last but matters.
    gemini_models: str = "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemma-4-26b-a4b-it"
    # These understand more and give only 20 free answers a day each. So they come first for messages that the rules
    # do not fully understand, and are not used for "two masala dosas".
    better_models: str = "gemini-4-hydrogen,gemini-3.8-flash,gemini-3.6-flash"

    @property
    def for_simple(self) -> list[str]:
        return [m.strip() for m in self.gemini_models.split(",") if m.strip()]

    @property
    def for_hard(self) -> list[str]:
        return [m.strip() for m in self.better_models.split(",") if m.strip()] + self.for_simple

    @property
    def address(self) -> str:
        if self.public_url:
            return self.public_url.rstrip("/")
        if self.vercel_project_production_url:
            return f"https://{self.vercel_project_production_url}"
        return "http://localhost:8000"

    @property
    def is_https(self) -> bool:
        return self.address.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
