"""Settings, read from the environment (prefix ``HARNESS_``) or a local ``.env`` file."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Provider = Literal["mock", "gemini", "anthropic"]

DEFAULT_MODELS: dict[Provider, str] = {
    "mock": "rule-based-v1",
    "gemini": "gemini-3.8-flash",
    "anthropic": "claude-opus-5-6",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HARNESS_", env_file=".env", extra="ignore", populate_by_name=True
    )

    # LLM
    llm_provider: Provider = "mock"
    llm_model: str | None = None
    llm_request_timeout_s: float = Field(default=60, gt=0)
    llm_max_retries: int = Field(default=4, ge=0)
    llm_max_output_tokens: int = Field(default=16_000, gt=0)
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("GEMINI_API_KEY", "gemini_api_key")
    )
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "anthropic_api_key")
    )

    # Execution limits. A request may lower the first three but never raise them.
    max_steps: int = Field(default=12, gt=0)
    max_seconds: float = Field(default=180, gt=0)
    max_tool_calls: int = Field(default=20, gt=0)
    max_identical_calls: int = Field(default=3, gt=0)
    max_malformed_responses: int = Field(default=3, gt=0)

    # Tools
    tool_timeout_s: float = Field(default=5, gt=0)
    tool_max_attempts: int = Field(default=3, gt=0)
    tool_backoff_base_s: float = Field(default=0.2, ge=0)
    tool_backoff_max_s: float = Field(default=2, ge=0)
    tool_faults: str = ""  # e.g. "get_service_status=timeout:2,create_incident=error:1"

    # Approval
    approval_ttl_s: float = Field(default=3600, gt=0)

    # Durability
    database_url: str = "sqlite:///harness.db"
    lease_ttl_s: float = Field(default=20, gt=0)
    sweep_interval_s: float = Field(default=10, gt=0)

    # Service
    api_key: SecretStr | None = None
    log_level: str = "INFO"
    data_dir: Path = Path(__file__).parent / "data"

    @property
    def model(self) -> str:
        return self.llm_model or DEFAULT_MODELS[self.llm_provider]
