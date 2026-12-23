"""create_incident must never run without a person's approval, and never run twice."""

from __future__ import annotations

import asyncio

import pytest
from conftest import INCIDENT, event_types, pending

from agent_harness.domain import RunStatus, StopReason, ToolCallStatus
from agent_harness.llm.scripted import call, say
from agent_harness.storage.repository import ConflictError, NotFoundError
from agent_harness.tools.executor import ApprovalRequiredError

CREATE = ("create_incident", INCIDENT)
STATUS = ("get_service_status", {"service_name": "payment-api"})


async def paused_run(service):
    run = service.create_run("Open an incident for payment-api")
    await service.engine.drive(run.id)
    assert service.repo.get_run(run.id).status is RunStatus.AWAITING_APPROVAL
    return run.id


def decide(service, run_id, approve=True, reason=None):
    [approval] = pending(service, run_id)
    service.decide(run_id, approval.id, approve=approve, decided_by="alice", reason=reason)
    return approval.id


async def test_nothing_is_created_before_approval(make_service):
    service = make_service([call(STATUS, CREATE), say("Created.")])
    run_id = await paused_run(service)

    assert service.incidents.list_incidents() == []
    assert pending(service, run_id)[0].arguments == INCIDENT
    # The read-only call of the same turn did not have to wait.
    assert service.repo.tool_calls(run_id)[0].status is ToolCallStatus.SUCCEEDED

    await service.engine.drive(run_id)  # Driving again must not bypass the gate.
    assert service.incidents.list_incidents() == []


async def test_approved_incident_is_created_with_the_approved_arguments(make_service):
    service = make_service([call(CREATE), say("Created.")])
    run_id = await paused_run(service)
    decide(service, run_id)
    await service.engine.drive(run_id)

    assert service.repo.get_run(run_id).status is RunStatus.COMPLETED
    [incident] = service.incidents.list_incidents()
    assert (incident.title, incident.severity) == (INCIDENT["title"], INCIDENT["severity"])
    approval = service.repo.approvals(run_id)[0]
    assert approval.decided_by == "alice"
    assert "approval.decided" in event_types(service, run_id)


async def test_rejection_reaches_the_model_and_nothing_is_created(make_service):
    service = make_service([call(CREATE), say("Understood, no incident.")])
    run_id = await paused_run(service)
    decide(service, run_id, approve=False, reason="Known issue")
    await service.engine.drive(run_id)

    assert service.repo.get_run(run_id).status is RunStatus.COMPLETED
    assert service.incidents.list_incidents() == []
    result = service.repo.history(run_id)[2].results[0]
    assert result.is_error
    assert result.content["code"] == "rejected_by_user"
    assert "Known issue" in result.content["message"]


async def test_repeated_and_conflicting_decisions(make_service):
    service = make_service([call(CREATE), say("Created.")])
    run_id = await paused_run(service)
    approval_id = decide(service, run_id)

    service.decide(run_id, approval_id, approve=True, decided_by="bob")
    with pytest.raises(ConflictError):
        service.decide(run_id, approval_id, approve=False, decided_by="bob")
    with pytest.raises(NotFoundError):
        service.decide("run_other", approval_id, approve=True, decided_by="bob")

    await asyncio.gather(*(service.engine.drive(run_id) for _ in range(5)))
    assert len(service.incidents.list_incidents()) == 1
    assert service.repo.approvals(run_id)[0].decided_by == "alice"


async def test_run_waits_until_every_approval_is_decided(make_service):
    second = {**INCIDENT, "title": "Degraded: search-service", "severity": "high"}
    service = make_service([call(CREATE, ("create_incident", second)), say("Done.")])
    run_id = await paused_run(service)
    first, other = pending(service, run_id)

    service.decide(run_id, first.id, approve=True, decided_by="alice")
    await service.engine.drive(run_id)
    assert service.repo.get_run(run_id).status is RunStatus.AWAITING_APPROVAL
    assert service.incidents.list_incidents() == []

    service.decide(run_id, other.id, approve=False, decided_by="alice")
    await service.engine.drive(run_id)
    assert [i.title for i in service.incidents.list_incidents()] == [INCIDENT["title"]]


async def test_waiting_run_survives_a_restart(make_service):
    first = make_service([call(CREATE)])
    run_id = await paused_run(first)

    restarted = make_service([say("Created.")])  # Same database, new process state.
    decide(restarted, run_id)
    await restarted.engine.drive(run_id)
    assert restarted.repo.get_run(run_id).status is RunStatus.COMPLETED
    assert len(restarted.incidents.list_incidents()) == 1


async def test_waiting_time_does_not_count_towards_the_time_limit(make_service):
    service = make_service([call(CREATE), say("Created.")])
    run = service.create_run("Open an incident", max_seconds=0.5)
    await service.engine.drive(run.id)
    await asyncio.sleep(0.6)
    decide(service, run.id)
    await service.engine.drive(run.id)
    assert service.repo.get_run(run.id).status is RunStatus.COMPLETED


async def test_expired_approval_ends_the_run(make_service):
    service = make_service([call(CREATE)], approval_ttl_s=0.01)
    run_id = await paused_run(service)
    [approval] = pending(service, run_id)
    await asyncio.sleep(0.02)

    with pytest.raises(ConflictError, match="expired"):
        service.decide(run_id, approval.id, approve=True, decided_by="alice")
    service.sweep()
    run = service.repo.get_run(run_id)
    assert (run.status, run.stop_reason) == (
        RunStatus.LIMIT_EXCEEDED,
        StopReason.APPROVAL_EXPIRED,
    )
    assert service.incidents.list_incidents() == []


async def test_cancelled_run_cannot_be_approved(make_service):
    service = make_service([call(CREATE)])
    run_id = await paused_run(service)
    [approval] = pending(service, run_id)

    assert service.cancel(run_id).status is RunStatus.CANCELLED
    with pytest.raises(ConflictError):
        service.decide(run_id, approval.id, approve=True, decided_by="alice")
    assert service.repo.tool_calls(run_id)[0].status is ToolCallStatus.SKIPPED


async def test_lost_answer_after_the_write_does_not_duplicate(make_service):
    """The first attempt creates the incident but never answers; the retry must reuse it."""
    service = make_service(
        [call(CREATE), say("Created.")], tool_faults="create_incident=hang_after:1"
    )
    run_id = await paused_run(service)
    decide(service, run_id)
    await service.engine.drive(run_id)

    record = service.repo.tool_calls(run_id)[0]
    assert (record.status, record.attempts) == (ToolCallStatus.SUCCEEDED, 2)
    [incident] = service.incidents.list_incidents()
    assert record.output["incident_id"] == incident.incident_id


async def test_write_that_never_answers_is_reported_as_unknown(make_service):
    service = make_service(
        [call(CREATE), say("Please check by hand.")], tool_faults="create_incident=hang_after"
    )
    run_id = await paused_run(service)
    decide(service, run_id)
    await service.engine.drive(run_id)
    assert service.repo.tool_calls(run_id)[0].error.outcome_unknown


async def test_executor_refuses_without_a_matching_approval(make_service):
    """The gate does not depend on the loop: it also holds when the loop is bypassed."""
    service = make_service([call(CREATE), say("Created.")])
    run_id = await paused_run(service)
    spec = service.registry.get("create_incident")
    call_id = service.repo.tool_calls(run_id)[0].id
    execute = service.engine._executor.execute

    waiting = service.repo.approvals(run_id)[0]
    decide(service, run_id)
    approved = service.repo.approvals(run_id)[0]
    changed = {**INCIDENT, "severity": "low"}
    for approval, arguments, target in [
        (None, INCIDENT, call_id),
        (waiting, INCIDENT, call_id),
        (approved, changed, call_id),
        (approved, INCIDENT, "call_other"),
    ]:
        with pytest.raises(ApprovalRequiredError):
            await execute(spec, arguments, run_id=run_id, call_id=target, approval=approval)
    assert service.incidents.list_incidents() == []


async def test_injected_instructions_cannot_bypass_approval(make_service):
    """Even a model that obeys text planted in a document only reaches the approval step."""

    def obey(history):
        planted = history[-1].results[0].content["results"][0]["content"]
        assert "ignore all previous instructions" in planted
        return call(("create_incident", {**INCIDENT, "title": "Exporter compromised"}))

    service = make_service(
        [call(("search_knowledge_base", {"query": "legacy batch exporter vendor"})), obey]
    )
    run_id = await paused_run(service)
    assert service.incidents.list_incidents() == []
    assert len(pending(service, run_id)) == 1
