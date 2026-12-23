"""Anthropic Claude through the Messages API."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any, cast

import anthropic
from anthropic.types.beta import BetaMessage, BetaMessageParam, BetaToolParam

from agent_harness.domain import (
    AssistantMessage,
    Message,
    ToolCall,
    ToolResultsMessage,
    UserMessage,
)
from agent_harness.llm.base import LLMError, LLMResponse, Stop, checked
from agent_harness.serialization import to_json
from agent_harness.tools.base import ToolSpec

_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicClient:
    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_s: float,
        max_retries: int,
        max_output_tokens: int,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self._model = model
        self._max_output_tokens = max_output_tokens
        # With no key the SDK looks for its other credential sources.
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key, timeout=timeout_s, max_retries=max_retries
        )

    async def complete(
        self, *, system: str, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> LLMResponse:
        try:
            response = await self._client.beta.messages.create(
                model=self._model,
                max_tokens=self._max_output_tokens,
                system=system,
                messages=[_to_param(m) for m in history],
                tools=[_tool_param(t) for t in tools],
                output_config={"effort": "medium"},
                cache_control={"type": "ephemeral"},
                # If a safety classifier declines, the API retries on another model.
                fallbacks="default",
                betas=[_FALLBACK_BETA],
            )
        except anthropic.RateLimitError as exc:
            raise LLMError(f"Claude is still rate limited after retries: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Claude API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"Claude request failed: {type(exc).__name__}") from exc
        except (anthropic.AnthropicError, TypeError) as exc:
            # The SDK raises before sending when it finds no credentials.
            raise LLMError(f"Claude client error: {exc}") from exc
        return parse_response(response)


def _tool_param(tool: ToolSpec) -> BetaToolParam:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.json_schema(),
    }


def _to_param(message: Message) -> BetaMessageParam:
    match message:
        case UserMessage():
            return {"role": "user", "content": message.text}
        case AssistantMessage():
            return {"role": "assistant", "content": message.provider_content}
        case ToolResultsMessage():
            return {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": r.provider_id or r.call_id,
                        "content": to_json(r.content),
                        "is_error": r.is_error,
                    }
                    for r in message.results
                ],
            }


def parse_response(response: BetaMessage) -> LLMResponse:
    usage = response.usage
    return replace(
        _parse(response),
        input_tokens=usage.input_tokens
        + (usage.cache_read_input_tokens or 0)
        + (usage.cache_creation_input_tokens or 0),
        output_tokens=usage.output_tokens,
    )


def _parse(response: BetaMessage) -> LLMResponse:
    reason = response.stop_reason
    if reason == "refusal":
        category = getattr(response.stop_details, "category", None)
        return LLMResponse(Stop.REFUSED, detail=f"Refused (category: {category})")
    if reason not in ("end_turn", "tool_use", "stop_sequence"):
        # max_tokens, schema_enforcement_failed, ...: tool calls may be cut short.
        return LLMResponse(Stop.MALFORMED, detail=f"Stop reason: {reason}")

    content = _echoable(response)
    message = AssistantMessage(
        text="".join(b["text"] for b in content if b["type"] == "text"),
        tool_calls=[
            ToolCall(
                provider_id=b["id"],
                name=b["name"],
                arguments=b["input"] if isinstance(b["input"], dict) else None,
            )
            for b in content
            if b["type"] == "tool_use"
        ],
        provider_content=content,
    )
    return checked(LLMResponse(Stop.OK, message))


def _echoable(response: BetaMessage) -> list[dict[str, Any]]:
    """Content to replay. Only text survives from before a mid-response model fallback."""
    blocks = [cast(dict[str, Any], b.to_dict(mode="json")) for b in response.content]
    last = max((i for i, b in enumerate(blocks) if b["type"] == "fallback"), default=0)
    return [b for i, b in enumerate(blocks) if i >= last or b["type"] in ("text", "fallback")]
