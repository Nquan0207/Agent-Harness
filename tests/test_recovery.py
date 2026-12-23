"""Crashes, restarts and competing workers."""

from __future__ import annotations

import asyncio

from agent_harness.domain import RunStatus
from agent_harness.llm.scripted import call, say

STATUS = ("get_service_status", {"service_name": "auth-service"})


async def test_only_one_worker_drives_a_run(make_service):
    service = make_service([call(STATUS), say("Healthy.")], llm_delay_s=0.02)
    run = service.create_run("Check auth-service")
    await asyncio.gather(*(service.engine.drive(run.id) for _ in range(5)))

    finished = service.repo.get_run(run.id)
    assert (finished.status, finished.steps) == (RunStatus.COMPLETED, 2)


async def test_shutdown_leaves_the_run_resumable(make_service):
    service = make_service([say("Never sent.")], llm_delay_s=30)
    run = service.create_run("Check auth-service")
    service.drive_in_background(run.id)
    await asyncio.sleep(0.05)
    await service.shutdown()
    assert service.repo.get_run(run.id).status is RunStatus.RUNNING

    restarted = make_service([say("Healthy.")])
    await restarted.engine.drive(run.id)
    assert restarted.repo.get_run(run.id).status is RunStatus.COMPLETED


async def test_sweep_resumes_a_run_whose_worker_died(make_service):
    service = make_service([say("Healthy.")], lease_ttl_s=0.05)
    run = service.create_run("Check auth-service")
    assert service.repo.acquire_lease(run.id, "dead-worker", 0.05)

    service.sweep()
    assert not service._tasks  # The lease is still valid.
    await asyncio.sleep(0.06)
    service.sweep()
    await asyncio.gather(*service._tasks)
    assert service.repo.get_run(run.id).status is RunStatus.COMPLETED


async def test_worker_stops_when_it_loses_its_lease(make_service):
    service = make_service([say("Stale.")], llm_delay_s=30, lease_ttl_s=0.04)
    run = service.create_run("Check auth-service")
    worker = asyncio.create_task(service.engine.drive(run.id))
    await asyncio.sleep(0.005)
    from sqlalchemy import update

    from agent_harness.storage.models import RunRow

    with service.repo._sessions.begin() as db:
        db.execute(update(RunRow).values(lease_owner="other-worker"))
    await asyncio.wait_for(worker, timeout=2)
    assert service.repo.get_run(run.id).status is RunStatus.RUNNING


async def test_cancel_stops_a_running_run(make_service):
    service = make_service([call(STATUS), say("Unwanted.")], llm_delay_s=0.05)
    run = service.create_run("Check auth-service")
    worker = asyncio.create_task(service.engine.drive(run.id))
    await asyncio.sleep(0.02)
    service.cancel(run.id)
    await worker
    finished = service.repo.get_run(run.id)
    assert finished.status is RunStatus.CANCELLED
    assert finished.steps == 1
