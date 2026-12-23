"""Translation between the SDK types and the harness types. No network involved."""

from __future__ import annotations

from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from anthropic.types.beta import BetaMessage
from google.genai import errors, types

from agent_harness.domain import ToolResult, ToolResultsMessage, UserMessage
from agent_harness.llm import anthropic as claude
from agent_harness.llm import gemini
from agent_harness.llm.base import LLMError, Stop

OPTIONS = {"model": "m", "timeout_s": 1, "max_retries": 0, "max_output_tokens": 100}


def capture(answer):
    """An async SDK method that records its arguments and returns or raises ``answer``."""

    async def method(**kwargs):
        method.kwargs = kwargs
        if isinstance(answer, Exception):
            raise answer
        return answer

    return method


def gemini_response(reason="STOP", parts=()):
    return types.GenerateContentResponse.model_validate(
        {
            "candidates": [
                {"content": {"role": "model", "parts": list(parts)}, "finish_reason": reason}
            ],
            "usage_metadata": {
                "prompt_token_count": 7,
                "candidates_token_count": 2,
                "thoughts_token_count": 3,
            },
        }
    )


GEMINI_CALL = {
    "function_call": {"id": "f1", "name": "get_service_status", "args": {"service_name": "cdn"}},
    "thought_signature": b"\x00\xffsig",
}


def test_gemini_parses_calls_and_usage():
    parsed = gemini.parse_response(gemini_response(parts=[GEMINI_CALL]))
    assert parsed.stop is Stop.OK
    [call] = parsed.message.tool_calls
    assert (call.provider_id, call.arguments) == ("f1", {"service_name": "cdn"})
    assert (parsed.input_tokens, parsed.output_tokens) == (7, 5)


@pytest.mark.parametrize(
    ("reason", "parts", "stop"),
    [
        ("STOP", [], Stop.MALFORMED),
        ("STOP", [{"text": "hidden", "thought": True}], Stop.MALFORMED),
        ("MAX_TOKENS", [{"text": "cut of"}], Stop.MALFORMED),
        ("MALFORMED_FUNCTION_CALL", [], Stop.MALFORMED),
        ("SAFETY", [], Stop.REFUSED),
        ("STOP", [{"text": "hello"}], Stop.OK),
    ],
)
def test_gemini_finish_reasons(reason, parts, stop):
    assert gemini.parse_response(gemini_response(reason, parts)).stop is stop


def test_gemini_without_candidates_or_with_a_blocked_prompt():
    assert gemini.parse_response(types.GenerateContentResponse()).stop is Stop.MALFORMED
    blocked = types.GenerateContentResponse.model_validate(
        {"prompt_feedback": {"block_reason": "SAFETY"}}
    )
    assert gemini.parse_response(blocked).stop is Stop.REFUSED


async def test_gemini_request_replays_signatures_and_results(make_service):
    message = gemini.parse_response(gemini_response(parts=[GEMINI_CALL])).message
    message = type(message).model_validate_json(message.model_dump_json())  # As stored.
    result = ToolResult(call_id="c1", provider_id="f1", name="x", content={"a": 1}, is_error=True)
    method = capture(gemini_response(parts=[{"text": "ok"}]))
    sdk = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=method)))
    client = gemini.GeminiClient(api_key="k", client=sdk, **OPTIONS)
    await client.complete(
        system="s",
        history=[UserMessage(text="hi"), message, ToolResultsMessage(results=[result])],
        tools=list(make_service([]).registry),
    )

    user, model, tool = method.kwargs["contents"]
    assert user.parts[0].text == "hi"
    assert model.parts[0].thought_signature == b"\x00\xffsig"
    assert model.parts[0].function_call.id == "f1"
    assert tool.parts[0].function_response.id == "f1"
    assert tool.parts[0].function_response.response == {"error": {"a": 1}}
    assert method.kwargs["config"].automatic_function_calling.disable is True


async def test_gemini_errors_become_llm_errors():
    error = errors.ClientError(429, {"error": {"message": "quota", "status": "EXHAUSTED"}})
    sdk = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=capture(error)))
    )
    client = gemini.GeminiClient(api_key="k", client=sdk, **OPTIONS)
    with pytest.raises(LLMError, match="429"):
        await client.complete(system="s", history=[UserMessage(text="hi")], tools=[])


def claude_response(content, stop_reason="end_turn"):
    return BetaMessage.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-6",
            "content": content,
            "stop_reason": stop_reason,
            "usage": {"input_tokens": 4, "cache_read_input_tokens": 6, "output_tokens": 2},
        }
    )


THINKING = {"type": "thinking", "thinking": "", "signature": "sig"}
CLAUDE_CALL = {"type": "tool_use", "id": "t1", "name": "get_service_status", "input": {"a": 1}}


def test_claude_keeps_thinking_blocks_for_replay():
    parsed = claude.parse_response(claude_response([THINKING, CLAUDE_CALL], "tool_use"))
    assert parsed.stop is Stop.OK
    assert [c.provider_id for c in parsed.message.tool_calls] == ["t1"]
    assert parsed.message.provider_content[0]["signature"] == "sig"
    assert parsed.input_tokens == 10


@pytest.mark.parametrize(
    ("reason", "stop"),
    [
        ("max_tokens", Stop.MALFORMED),
        ("schema_enforcement_failed", Stop.MALFORMED),
        ("refusal", Stop.REFUSED),
    ],
)
def test_claude_never_runs_calls_from_an_unfinished_turn(reason, stop):
    parsed = claude.parse_response(claude_response([CLAUDE_CALL], reason))
    assert parsed.stop is stop
    assert parsed.message.tool_calls == []


def test_claude_drops_the_declined_part_after_a_fallback():
    fallback = {
        "type": "fallback",
        "from": {"model": "a"},
        "to": {"model": "b"},
        "trigger": {"type": "refusal", "category": "cyber"},
    }
    late = {**CLAUDE_CALL, "id": "t2"}
    content = [THINKING, CLAUDE_CALL, fallback, late]
    message = claude.parse_response(claude_response(content, "tool_use")).message
    assert [c.provider_id for c in message.tool_calls] == ["t2"]
    assert [b["type"] for b in message.provider_content] == ["fallback", "tool_use"]
    assert message.provider_content[0]["from"] == {"model": "a"}  # The API's field name.


async def test_claude_request_and_errors(make_service):
    message = claude.parse_response(claude_response([CLAUDE_CALL], "tool_use")).message
    result = ToolResult(call_id="c1", provider_id="t1", name="x", content={"a": 1})
    method = capture(claude_response([{"type": "text", "text": "ok"}]))
    sdk = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=method)))
    client = claude.AnthropicClient(api_key=None, client=sdk, **OPTIONS)
    history = [UserMessage(text="hi"), message, ToolResultsMessage(results=[result])]
    response = await client.complete(
        system="s", history=history, tools=list(make_service([]).registry)
    )
    assert response.message.text == "ok"
    assert method.kwargs["messages"][2]["content"][0]["tool_use_id"] == "t1"
    assert {t["name"] for t in method.kwargs["tools"]} >= {"create_incident"}

    request = httpx2.Request("POST", "https://example.invalid")
    sdk.beta.messages.create = capture(anthropic.APITimeoutError(request))
    with pytest.raises(LLMError, match="APITimeoutError"):
        await client.complete(system="s", history=history, tools=[])
