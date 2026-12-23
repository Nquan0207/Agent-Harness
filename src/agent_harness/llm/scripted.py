"""An LLM that replays prepared responses, for tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from agent_harness.domain import AssistantMessage, Message, ToolCall
from agent_harness.llm.base import LLMResponse, Stop
from agent_harness.tools.base import ToolSpec

Step = LLMResponse | Exception | Callable[[Sequence[Message]], LLMResponse]


def say(text: str) -> LLMResponse:
    return LLMResponse(Stop.OK, AssistantMessage(text=text), input_tokens=10, output_tokens=5)


def call(*calls: tuple[str, dict[str, Any] | None], text: str = "") -> LLMResponse:
    tool_calls = [ToolCall(name=name, arguments=arguments) for name, arguments in calls]
    message = AssistantMessage(text=text, tool_calls=tool_calls)
    return LLMResponse(Stop.OK, message, input_tokens=10, output_tokens=5)


def malformed(detail: str = "The response was empty.") -> LLMResponse:
    return LLMResponse(Stop.MALFORMED, detail=detail)


class ScriptedLLM:
    def __init__(self, steps: Iterable[Step], *, delay_s: float = 0) -> None:
        self._steps = iter(steps)
        self._delay_s = delay_s
        self.seen: list[list[Message]] = []

    async def complete(
        self, *, system: str, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> LLMResponse:
        self.seen.append(list(history))
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        step = next(self._steps)
        if isinstance(step, Exception):
            raise step
        return step if isinstance(step, LLMResponse) else step(history)
