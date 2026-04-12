from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    llm_provider: Literal["openai", "anthropic", "heuristic"] = "heuristic"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-4-6"

    request_timeout_s: float = 20.0

    @property
    def effective_provider(self) -> Literal["openai", "anthropic", "heuristic"]:
        """Fall back to heuristic if the configured provider has no key."""
        if self.llm_provider == "openai" and not self.openai_api_key:
            return "heuristic"
        if self.llm_provider == "anthropic" and not self.anthropic_api_key:
            return "heuristic"
        return self.llm_provider


@lru_cache
def get_settings() -> Settings:
    return Settings()
