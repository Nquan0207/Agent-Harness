"""Application service: what the API, the CLI and the evaluator all call."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from agent_harness.config import Settings
from agent_harness.domain import (
    Approval,
    Run,
    RunLimits,
    RunStatus,
    StopReason,
)
from agent_harness.engine.loop import AgentEngine
from agent_harness.llm.factory import LLMFactory, llm_factory
from agent_harness.storage.repository import (
    ConflictError,
    Repository,
    SqlIncidentSystem,
    create_db,
)
from agent_harness.tools.base import ToolRegistry
from agent_harness.tools.executor import RetryPolicy, ToolExecutor
from agent_harness.tools.faults import parse_fault_plan, with_faults
from agent_harness.tools.incidents import incident_spec
from agent_harness.tools.knowledge_base import KnowledgeBase
from agent_harness.tools.service_status import ServiceCatalog
from agent_harness.tracing import Tracer

logger = logging.getLogger(__name__)


class HarnessService:
    def __init__(self, settings: Settings, *, llm_for: LLMFactory | None = None) -> None:
        self.settings = settings
        sessions = create_db(settings.database_url)
        self.repo = Repository(sessions)
        self.tracer = Tracer(self.repo)
        self.incidents = SqlIncidentSystem(sessions)

        catalog = ServiceCatalog.load(settings.data_dir / "services.jsonl")
        faults = parse_fault_plan(settings.tool_faults)
        self.registry = ToolRegistry(
            with_faults(spec, faults)
            for spec in (
                KnowledgeBase.load(settings.data_dir / "kb_articles.jsonl").spec(),
                catalog.spec(),
                incident_spec(self.incidents),
            )
        )
        if unknown := faults.keys() - {spec.name for spec in self.registry}:
            raise ValueError(f"faults name unknown tools: {', '.join(sorted(unknown))}")

        self.engine = AgentEngine(
            repo=self.repo,
            tracer=self.tracer,
            registry=self.registry,
            executor=ToolExecutor(
                RetryPolicy(
                    timeout_s=settings.tool_timeout_s,
                    max_attempts=settings.tool_max_attempts,
                    backoff_base_s=settings.tool_backoff_base_s,
                    backoff_max_s=settings.tool_backoff_max_s,
                )
            ),
            llm_for=llm_for or llm_factory(settings, catalog),
            max_identical_calls=settings.max_identical_calls,
            max_malformed_responses=settings.max_malformed_responses,
            approval_ttl_s=settings.approval_ttl_s,
            lease_ttl_s=settings.lease_ttl_s,
        )
        self._tasks: set[asyncio.Task[None]] = set()

    # --- use cases --------------------------------------------------------------------

    def create_run(
        self,
        objective: str,
        *,
        max_steps: int | None = None,
        max_seconds: float | None = None,
        max_tool_calls: int | None = None,
    ) -> Run:
        """Store a new run. Requested limits can only tighten the configured ones."""
        s = self.settings
        limits = RunLimits(
            max_steps=min(max_steps or s.max_steps, s.max_steps),
            max_seconds=min(max_seconds or s.max_seconds, s.max_seconds),
            max_tool_calls=min(max_tool_calls or s.max_tool_calls, s.max_tool_calls),
        )
        run = self.repo.create_run(objective, s.llm_provider, s.model, limits)
        self.tracer.emit(
            run.id,
            0,
            "run.created",
            objective=objective,
            provider=run.provider,
            model=run.model,
            limits=limits.model_dump(),
        )
        return run

    def decide(
        self,
        run_id: str,
        approval_id: str,
        *,
        approve: bool,
        decided_by: str,
        reason: str | None = None,
    ) -> Approval:
        approval, changed = self.repo.decide_approval(
            run_id, approval_id, approve=approve, decided_by=decided_by, reason=reason
        )
        if changed:
            self.tracer.emit(
                run_id,
                self.repo.get_run(run_id).steps,
                "approval.decided",
                approval_id=approval.id,
                decision=approval.status,
                decided_by=decided_by,
                reason=reason,
            )
        return approval

    def cancel(self, run_id: str) -> Run:
        run = self.repo.get_run(run_id)
        if self.repo.finish_run(run_id, RunStatus.CANCELLED, StopReason.CANCELLED_BY_USER):
            self.tracer.emit(
                run_id,
                run.steps,
                "run.finished",
                status=RunStatus.CANCELLED,
                reason=StopReason.CANCELLED_BY_USER,
            )
        elif self.repo.get_run(run_id).status is not RunStatus.CANCELLED:
            raise ConflictError(f"run {run_id} already ended")
        return self.repo.get_run(run_id)

    # --- background work (API only) ---------------------------------------------------

    def drive_in_background(self, run_id: str) -> None:
        task = asyncio.create_task(self.engine.drive(run_id), name=run_id)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def sweep_approvals(self) -> None:
        """End runs whose approval was not decided in time."""
        for run_id in self.repo.expire_approvals():
            if self.repo.finish_run(
                run_id,
                RunStatus.LIMIT_EXCEEDED,
                StopReason.APPROVAL_EXPIRED,
                error="Nobody decided on the approval in time.",
            ):
                self.tracer.emit(
                    run_id,
                    self.repo.get_run(run_id).steps,
                    "run.finished",
                    status=RunStatus.LIMIT_EXCEEDED,
                    reason=StopReason.APPROVAL_EXPIRED,
                )

    def sweep(self) -> None:
        """Expire overdue approvals and pick up runs whose worker disappeared."""
        self.sweep_approvals()
        for run_id in self.repo.orphaned_runs(self.settings.lease_ttl_s):
            logger.warning("resuming orphaned run %s", run_id)
            self.drive_in_background(run_id)

    async def sweep_forever(self) -> None:
        while True:
            try:
                self.sweep()
            except Exception:
                logger.exception("sweep failed")
            await asyncio.sleep(self.settings.sweep_interval_s)

    async def shutdown(self) -> None:
        """Stop workers without ending their runs; the next start resumes them."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
