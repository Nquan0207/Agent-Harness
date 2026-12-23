"""Google Gemini through the google-genai SDK (``generate_content``)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import httpx
import httpx2
from google import genai
from google.genai import errors, types

from agent_harness.domain import (
    AssistantMessage,
    Message,
    ToolCall,
    ToolResultsMessage,
    UserMessage,
)
from agent_harness.llm.base import LLMError, LLMResponse, Stop, checked
from agent_harness.tools.base import ToolSpec

_REFUSALS = frozenset(
    {
        types.FinishReason.SAFETY,
        types.FinishReason.RECITATION,
        types.FinishReason.BLOCKLIST,
        types.FinishReason.PROHIBITED_CONTENT,
        types.FinishReason.SPII,
        types.FinishReason.MODEL_ARMOR,
    }
)


class GeminiClient:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_s: float,
        max_retries: int,
        max_output_tokens: int,
        client: genai.Client | None = None,
    ) -> None:
        self._model = model
        self._max_output_tokens = max_output_tokens
        self._client = client or genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(timeout_s * 1000),
                retry_options=types.HttpRetryOptions(attempts=max_retries + 1),
            ),
        )

    async def complete(
        self, *, system: str, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> LLMResponse:
        config = types.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=self._max_output_tokens,
            tools=[types.Tool(function_declarations=[_declaration(t) for t in tools])],
            # The harness owns the loop; the SDK must never run a tool by itself.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents: list[Any] = [_to_content(m) for m in history]
        try:
            response = await self._client.aio.models.generate_content(
                model=self._model, contents=contents, config=config
            )
        except errors.APIError as exc:
            raise LLMError(f"Gemini API error {exc.code} {exc.status}: {exc.message}") from exc
        except (httpx.HTTPError, httpx2.HTTPError, TimeoutError) as exc:
            raise LLMError(f"Gemini request failed: {type(exc).__name__}") from exc
        return parse_response(response)


def _declaration(tool: ToolSpec) -> types.FunctionDeclaration:
    return types.FunctionDeclaration(
        name=tool.name, description=tool.description, parameters_json_schema=tool.json_schema()
    )


def _to_content(message: Message) -> types.Content:
    match message:
        case UserMessage():
            return types.Content(role="user", parts=[types.Part(text=message.text)])
        case AssistantMessage():
            # JSON mode restores the bytes of thought signatures from base64.
            return types.Content.model_validate_json(message.provider_content)
        case ToolResultsMessage():
            return types.Content(
                role="user",
                parts=[
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=r.provider_id,
                            name=r.name,
                            response={"error" if r.is_error else "output": r.content},
                        )
                    )
                    for r in message.results
                ],
            )


def parse_response(response: types.GenerateContentResponse) -> LLMResponse:
    parsed = _parse(response)
    usage = response.usage_metadata
    if usage is None:
        return parsed
    return replace(
        parsed,
        input_tokens=usage.prompt_token_count or 0,
        output_tokens=(usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0),
    )


def _parse(response: types.GenerateContentResponse) -> LLMResponse:
    feedback = response.prompt_feedback
    if feedback and feedback.block_reason:
        return LLMResponse(Stop.REFUSED, detail=f"Prompt blocked: {feedback.block_reason.name}")
    if not response.candidates:
        return LLMResponse(Stop.MALFORMED, detail="The response had no candidates.")

    candidate = response.candidates[0]
    reason = candidate.finish_reason
    if reason in _REFUSALS:
        return LLMResponse(Stop.REFUSED, detail=f"Finish reason: {_name(reason)}")
    if reason is not types.FinishReason.STOP:
        # MAX_TOKENS, MALFORMED_FUNCTION_CALL, UNEXPECTED_TOOL_CALL, ...
        return LLMResponse(Stop.MALFORMED, detail=f"Finish reason: {_name(reason)}")

    content = candidate.content or types.Content(role="model", parts=[])
    parts = content.parts or []
    message = AssistantMessage(
        text="".join(p.text for p in parts if p.text and not p.thought),
        tool_calls=[
            ToolCall(
                provider_id=p.function_call.id,
                name=p.function_call.name or "",
                arguments=p.function_call.args or {},
            )
            for p in parts
            if p.function_call
        ],
        provider_content=content.model_dump_json(exclude_none=True),
    )
    return checked(LLMResponse(Stop.OK, message))


def _name(reason: types.FinishReason | None) -> str:
    return reason.name if reason else "missing"
