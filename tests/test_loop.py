"""The agent loop: success, malformed responses and execution limits."""

from __future__ import annotations

import asyncio

import pytest
from conftest import INCIDENT, event_types

from agent_harness.domain import RunStatus, StopReason, ToolCallStatus, ToolResultsMessage
from agent_harness.llm.base import LLMError, LLMResponse, Stop
from agent_harness.llm.scripted import call, malformed, say

STATUS = ("get_service_status", {"service_name": "auth-service"})
SEARCH = ("search_knowledge_base", {"query": "severity policy"})


async def drive(service, objective="Check auth-service", **limits):
    run = service.create_run(objective, **limits)
    await service.engine.drive(run.id)
    return service.repo.get_run(run.id)


async def test_answers_after_using_tools(make_service):
    service = make_service([call(STATUS), call(SEARCH), say("auth-service is healthy.")])
    run = await drive(service)

    assert run.status is RunStatus.COMPLETED
    assert run.final_answer == "auth-service is healthy."
    assert run.steps == 3
    assert (run.input_tokens, run.output_tokens) == (30, 15)
    assert [c.status for c in service.repo.tool_calls(run.id)] == [ToolCallStatus.SUCCEEDED] * 2
    assert event_types(service, run.id) == [
        "run.created",
        "llm.request",
        "llm.response",
        "tool.started",
        "tool.succeeded",
        "llm.request",
        "llm.response",
        "tool.started",
        "tool.succeeded",
        "llm.request",
        "llm.response",
        "run.finished",
    ]


async def test_parallel_calls_return_in_one_message_in_order(make_service):
    service = make_service([call(STATUS, SEARCH), say("Done.")])
    run = await drive(service)

    results = [m for m in service.repo.history(run.id) if isinstance(m, ToolResultsMessage)]
    assert len(results) == 1
    assert [r.name for r in results[0].results] == ["get_service_status", "search_knowledge_base"]


@pytest.mark.parametrize(
    ("bad_call", "code", "hint"),
    [
        (("delete_database", {}), "unknown_tool", "search_knowledge_base"),
        (("get_service_status", {"service": "x"}), "invalid_arguments", "service_name"),
        (("get_service_status", None), "invalid_arguments", "JSON object"),
        (("create_incident", {**INCIDENT, "severity": "SEV0"}), "invalid_arguments", "severity"),
    ],
)
async def test_bad_tool_calls_are_reported_so_the_model_can_recover(
    make_service, bad_call, code, hint
):
    service = make_service([call(bad_call), call(STATUS), say("Recovered.")])
    run = await drive(service)

    assert run.status is RunStatus.COMPLETED
    failed = service.repo.tool_calls(run.id)[0]
    assert failed.status is ToolCallStatus.FAILED
    assert failed.error.code == code
    assert hint in failed.error.message
    assert service.repo.approvals(run.id) == []


async def test_recovers_from_a_malformed_response(make_service):
    service = make_service([malformed("Finish reason: MAX_TOKENS"), say("Recovered.")])
    run = await drive(service)

    assert run.status is RunStatus.COMPLETED
    assert run.malformed_streak == 0
    nudge = service.repo.history(run.id)[1]
    assert nudge.synthetic
    assert "MAX_TOKENS" in nudge.text


async def test_gives_up_after_consecutive_malformed_responses(make_service):
    service = make_service([malformed()] * 5, max_malformed_responses=3)
    run = await drive(service)

    assert (run.status, run.stop_reason) == (RunStatus.FAILED, StopReason.MALFORMED_RESPONSES)
    assert run.steps == 3


async def test_refusal_and_provider_errors_fail_the_run(make_service):
    refused = await drive(make_service([LLMResponse(Stop.REFUSED, detail="Refused")]))
    assert (refused.status, refused.stop_reason) == (RunStatus.FAILED, StopReason.LLM_REFUSED)

    error = await drive(make_service([LLMError("Gemini API error 503")]))
    assert (error.status, error.stop_reason) == (RunStatus.FAILED, StopReason.LLM_ERROR)
    assert error.error == "Gemini API error 503"


async def test_unexpected_crash_fails_the_run_without_leaking_details(make_service):
    run = await drive(make_service([ValueError("password=hunter2")]))

    assert (run.status, run.stop_reason) == (RunStatus.FAILED, StopReason.INTERNAL_ERROR)
    assert "hunter2" not in run.error


async def test_step_limit(make_service):
    calls = [call(("search_knowledge_base", {"query": f"topic {i}"})) for i in range(10)]
    run = await drive(make_service(calls), max_steps=4)

    assert (run.status, run.stop_reason) == (RunStatus.LIMIT_EXCEEDED, StopReason.MAX_STEPS)
    assert run.steps == 4


async def test_time_limit_interrupts_a_slow_model(make_service):
    service = make_service([say("Too late.")], llm_delay_s=30)
    run = await asyncio.wait_for(drive(service, max_seconds=0.1), timeout=5)

    assert (run.status, run.stop_reason) == (RunStatus.LIMIT_EXCEEDED, StopReason.TIME_LIMIT)


async def test_time_limit_interrupts_a_slow_tool(make_service):
    service = make_service(
        [call(STATUS), say("Too late.")],
        tool_timeout_s=30,
        tool_faults="get_service_status=timeout",
    )
    run = await asyncio.wait_for(drive(service, max_seconds=0.2), timeout=5)

    assert run.stop_reason is StopReason.TIME_LIMIT


async def test_tool_call_limit_stops_before_running_the_excess(make_service):
    service = make_service([call(STATUS, SEARCH, STATUS)])
    run = await drive(service, max_tool_calls=2)

    assert run.stop_reason is StopReason.MAX_TOOL_CALLS
    assert {c.status for c in service.repo.tool_calls(run.id)} == {ToolCallStatus.SKIPPED}


async def test_repeating_the_same_call_is_detected(make_service):
    service = make_service([_repeat] * 10, max_identical_calls=3)
    run = await drive(service)

    assert (run.status, run.stop_reason) == (
        RunStatus.LIMIT_EXCEEDED,
        StopReason.REPEATED_TOOL_CALL,
    )
    assert run.steps == 4


def _repeat(_history):
    return call(STATUS)


def test_a_request_cannot_raise_the_configured_limits(make_service):
    service = make_service([], max_steps=5)
    assert service.create_run("Check it", max_steps=500).limits.max_steps == 5
    assert service.create_run("Check it", max_steps=2).limits.max_steps == 2
