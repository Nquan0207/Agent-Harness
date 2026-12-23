"""Tool behaviour, validation, timeouts and retries."""

from __future__ import annotations

from dataclasses import replace

import pytest

from agent_harness.domain import ToolCallStatus, ToolErrorCode
from agent_harness.tools.faults import Fault, FaultKind, parse_fault_plan


async def execute(service, name, arguments):
    events = []
    outcome = await service.engine._executor.execute(
        service.registry.get(name),
        arguments,
        run_id="run_1",
        call_id="call_1",
        on_event=lambda type_, data: events.append((type_, data)),
    )
    return outcome, events


async def test_search_ranks_the_best_article_first(make_service):
    outcome, _ = await execute(
        make_service([]), "search_knowledge_base", {"query": "payment-api error rate runbook"}
    )
    assert outcome.output["results"][0]["id"] == "KB-004"
    assert len(outcome.output["results"]) <= 3


async def test_search_without_matches_is_not_an_error(make_service):
    outcome, _ = await execute(
        make_service([]), "search_knowledge_base", {"query": "zebra unicorn"}
    )
    assert outcome.status is ToolCallStatus.SUCCEEDED
    assert outcome.output["results"] == []


@pytest.mark.parametrize("name", ["payment-api", "Payment API", "payment_api", "payments"])
async def test_service_names_are_matched_loosely(make_service, name):
    outcome, _ = await execute(make_service([]), "get_service_status", {"service_name": name})
    assert outcome.output["service_name"] == "payment-api"
    assert outcome.output["status"] == "outage"


async def test_unknown_service_is_not_retried_and_lists_the_options(make_service):
    outcome, _ = await execute(make_service([]), "get_service_status", {"service_name": "nope"})
    assert outcome.error.code is ToolErrorCode.NOT_FOUND
    assert "payment-api" in outcome.error.message
    assert outcome.attempts == 1


@pytest.mark.parametrize("fault", ["error:2", "timeout:2"])
async def test_transient_failures_are_retried(make_service, fault):
    service = make_service([], tool_faults=f"get_service_status={fault}")
    outcome, events = await execute(service, "get_service_status", {"service_name": "cdn-edge"})
    assert (outcome.status, outcome.attempts) == (ToolCallStatus.SUCCEEDED, 3)
    assert [data["will_retry"] for _, data in events] == [True, True]


@pytest.mark.parametrize(
    ("fault", "code", "attempts"),
    [
        ("error", ToolErrorCode.UNAVAILABLE, 3),
        ("timeout", ToolErrorCode.TIMEOUT, 3),
        ("fatal", ToolErrorCode.INTERNAL, 1),
        ("bad_output", ToolErrorCode.INVALID_OUTPUT, 1),
    ],
)
async def test_failures_that_cannot_be_recovered(make_service, fault, code, attempts):
    service = make_service([], tool_faults=f"get_service_status={fault}")
    outcome, _ = await execute(service, "get_service_status", {"service_name": "cdn-edge"})
    assert outcome.status is ToolCallStatus.FAILED
    assert (outcome.error.code, outcome.attempts) == (code, attempts)
    assert not outcome.error.outcome_unknown


async def test_a_crashing_tool_is_contained_and_its_details_stay_in_the_log(make_service):
    service = make_service([])
    spec = service.registry.get("get_service_status")

    async def crash(_arguments, _ctx):
        raise RuntimeError("password=hunter2")

    outcome = await service.engine._executor.execute(
        replace(spec, handler=crash),
        {"service_name": "cdn-edge"},
        run_id="run_1",
        call_id="call_1",
    )
    assert (outcome.error.code, outcome.attempts) == (ToolErrorCode.INTERNAL, 1)
    assert "hunter2" not in outcome.error.message


def test_schemas_sent_to_the_model(make_service):
    schemas = {spec.name: spec.json_schema() for spec in make_service([]).registry}
    incident = schemas["create_incident"]
    assert set(incident["required"]) == {"title", "description", "severity"}
    assert set(incident["properties"]) == {"title", "description", "severity"}
    assert incident["properties"]["severity"]["enum"] == ["low", "medium", "high", "critical"]
    assert all(schema["additionalProperties"] is False for schema in schemas.values())


def test_fault_plan_parsing(make_service):
    assert parse_fault_plan("a=timeout:2, b=error") == {
        "a": Fault(FaultKind.TIMEOUT, 2),
        "b": Fault(FaultKind.ERROR),
    }
    with pytest.raises(ValueError):
        parse_fault_plan("nonsense")
    with pytest.raises(ValueError, match="unknown tools"):
        make_service([], tool_faults="typo=error")
