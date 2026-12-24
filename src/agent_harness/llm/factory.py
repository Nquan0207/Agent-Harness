from __future__ import annotations

from collections.abc import Callable

from agent_harness.config import Settings
from agent_harness.llm.base import LLMClient, LLMError
from agent_harness.llm.rule_based import RuleBasedLLM
from agent_harness.tools.service_status import ServiceCatalog

#: Builds the client for a run's recorded provider and model.
LLMFactory = Callable[[str, str], LLMClient]


def llm_factory(settings: Settings, catalog: ServiceCatalog) -> LLMFactory:
    """A run keeps its provider for life, even if the default changes while it waits."""
    cache: dict[tuple[str, str], LLMClient] = {}

    def build(provider: str, model: str) -> LLMClient:
        timeout_s = settings.llm_request_timeout_s
        max_retries = settings.llm_max_retries
        max_output_tokens = settings.llm_max_output_tokens
        match provider:
            case "mock":
                return RuleBasedLLM(catalog)
            case "gemini":
                from agent_harness.llm.gemini import GeminiClient

                if not settings.gemini_api_key:  # Missing, or left empty in .env.
                    raise LLMError("GEMINI_API_KEY is not set.")
                return GeminiClient(
                    api_key=settings.gemini_api_key.get_secret_value(),
                    model=model,
                    timeout_s=timeout_s,
                    max_retries=max_retries,
                    max_output_tokens=max_output_tokens,
                )
            case "anthropic":
                from agent_harness.llm.anthropic import AnthropicClient

                key = settings.anthropic_api_key
                return AnthropicClient(
                    api_key=key.get_secret_value() if key else None,
                    model=model,
                    timeout_s=timeout_s,
                    max_retries=max_retries,
                    max_output_tokens=max_output_tokens,
                )
            case _:
                raise LLMError(f"Unknown LLM provider {provider!r}.")

    def get(provider: str, model: str) -> LLMClient:
        key = (provider, model)
        if key not in cache:
            cache[key] = build(provider, model)
        return cache[key]

    return get
