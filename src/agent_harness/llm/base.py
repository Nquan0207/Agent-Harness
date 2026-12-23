"""The contract between the engine and any LLM provider."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from agent_harness.domain import AssistantMessage, Message
from agent_harness.tools.base import ToolSpec


class Stop(StrEnum):
    #: The model finished, or asked for tools. The message can be trusted.
    OK = "ok"
    #: Empty, truncated or unparsable. The message must be discarded.
    MALFORMED = "malformed"
    #: The provider declined to answer.
    REFUSED = "refused"


@dataclass(frozen=True)
class LLMResponse:
    stop: Stop
    message: AssistantMessage = field(default_factory=AssistantMessage)
    detail: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


class LLMError(Exception):
    """The provider could not be reached or rejected the request, after SDK retries."""


class LLMClient(Protocol):
    async def complete(
        self, *, system: str, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> LLMResponse: ...


def checked(response: LLMResponse) -> LLMResponse:
    """Downgrade an "ok" response with neither text nor tool calls to malformed."""
    message = response.message
    if response.stop is Stop.OK and not message.tool_calls and not message.text.strip():
        return LLMResponse(
            Stop.MALFORMED,
            detail="The response was empty.",
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )
    return response
