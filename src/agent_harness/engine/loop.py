"""The agent loop.

The loop keeps no state of its own. Each turn it reads the run from the database and decides
the next action from the last message, so a run can stop at any point (approval, crash,
restart) and continue by calling :meth:`AgentEngine.drive` again:

    last message            next action
    ----------------------  ------------------------------------------
    user / tool results     ask the LLM
    assistant + tool calls  settle the calls, or pause for approval
    assistant, text only    finish
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Sequence
from typing import Any

from agent_harness.domain import (
    Approval,
    ApprovalStatus,
    AssistantMessage,
    Message,
    Run,
    RunStatus,
    StopReason,
    ToolCallRecord,
    ToolCallStatus,
    ToolError,
    ToolErrorCode,
    ToolResult,
    ToolResultsMessage,
    UserMessage,
    new_id,
)
from agent_harness.engine import limits
from agent_harness.engine.prompts import MALFORMED_NUDGE, SYSTEM_PROMPT
from agent_harness.llm.base import LLMError, Stop
from agent_harness.llm.factory import LLMFactory
from agent_harness.storage.repository import Repository
from agent_harness.tools.base import ToolOutcome, ToolRegistry, ToolSpec
from agent_harness.tools.executor import ToolExecutor
from agent_harness.tracing import Tracer

logger = logging.getLogger(__name__)


class AgentEngine:
    def __init__(
        self,
        *,
        repo: Repository,
        tracer: Tracer,
        registry: ToolRegistry,
        executor: ToolExecutor,
        llm_for: LLMFactory,
        max_identical_calls: int,
        max_malformed_responses: int,
        approval_ttl_s: float,
        lease_ttl_s: float,
    ) -> None:
        self._repo = repo
        self._tracer = tracer
        self._registry = registry
        self._executor = executor
        self._llm_for = llm_for
        self._max_identical_calls = max_identical_calls
        self._max_malformed_responses = max_malformed_responses
        self._approval_ttl_s = approval_ttl_s
        self._lease_ttl_s = lease_ttl_s

    async def drive(self, run_id: str) -> None:
        """Advance a run until it ends or needs a person. Safe to call at any time."""
        owner = new_id("worker")
        if not self._repo.acquire_lease(run_id, owner, self._lease_ttl_s):
            return  # Not runnable, or another worker has it.
        loop = asyncio.create_task(self._loop(run_id))
        heartbeat = asyncio.create_task(self._heartbeat(run_id, owner, loop))
        try:
            await loop
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current and current.cancelling():
                loop.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await loop
                raise  # We are shutting down; the run stays resumable.
            logger.warning("lost the lease on %s; another worker continues it", run_id)
        except Exception as exc:
            logger.exception("run %s crashed", run_id)
            self._finish(
                self._repo.get_run(run_id),
                RunStatus.FAILED,
                StopReason.INTERNAL_ERROR,
                error=f"Internal error ({type(exc).__name__}). See the logs.",
            )
        finally:
            heartbeat.cancel()
            self._repo.release_lease(run_id, owner)

    async def _heartbeat(self, run_id: str, owner: str, loop: asyncio.Task[None]) -> None:
        while True:
            await asyncio.sleep(self._lease_ttl_s / 4)
            if not self._repo.renew_lease(run_id, owner, self._lease_ttl_s):
                loop.cancel()
                return

    async def _loop(self, run_id: str) -> None:
        run = self._repo.get_run(run_id)
        # Only working time counts; time spent waiting for approval does not.
        clock_start = time.monotonic() - run.active_seconds
        while True:
            run = self._repo.get_run(run_id)
            if run.status is not RunStatus.RUNNING:
                return  # Cancelled, or finished elsewhere.
            active = time.monotonic() - clock_start
            self._repo.save_active_seconds(run_id, active)
            time_left = run.limits.max_seconds - active

            history = self._repo.history(run_id)
            last = history[-1]
            if isinstance(last, AssistantMessage) and last.tool_calls:
                await self._settle_tool_calls(run, len(history) - 1, time_left)
            elif isinstance(last, AssistantMessage):
                self._finish(run, RunStatus.COMPLETED, StopReason.FINISHED, final_answer=last.text)
            elif breach := limits.check_before_step(run, active):
                self._stop(run, breach)
            else:
                await self._ask_llm(run, history, time_left)

    # --- LLM turn -------------------------------------------------------------------

    async def _ask_llm(self, run: Run, history: Sequence[Message], time_left: float) -> None:
        step = run.steps + 1
        self._emit(run, "llm.request", step=step, messages=len(history), model=run.model)
        started = time.monotonic()
        try:
            async with asyncio.timeout(time_left) as deadline:
                response = await self._llm_for(run.provider, run.model).complete(
                    system=SYSTEM_PROMPT, history=history, tools=list(self._registry)
                )
        except LLMError as exc:
            self._finish(run, RunStatus.FAILED, StopReason.LLM_ERROR, error=str(exc))
            return
        except TimeoutError:
            if not deadline.expired():
                raise
            self._stop(run, limits.time_limit(run))
            return

        malformed = response.stop is Stop.MALFORMED
        self._repo.record_step(
            run.id,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            malformed=malformed,
        )
        self._emit(
            run,
            "llm.response",
            step=step,
            outcome=response.stop,
            detail=response.detail,
            text=response.message.text,
            tool_calls=[
                {"call_id": c.id, "name": c.name, "arguments": c.arguments}
                for c in response.message.tool_calls
            ],
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=round((time.monotonic() - started) * 1000, 1),
        )
        if response.stop is Stop.REFUSED:
            self._finish(run, RunStatus.FAILED, StopReason.LLM_REFUSED, error=response.detail)
        elif not malformed:
            self._repo.append_message(run.id, response.message)
        elif run.malformed_streak + 1 >= self._max_malformed_responses:
            self._finish(
                run,
                RunStatus.FAILED,
                StopReason.MALFORMED_RESPONSES,
                error=f"{run.malformed_streak + 1} unusable responses in a row. "
                f"Last: {response.detail}",
            )
        else:
            nudge = MALFORMED_NUDGE.format(detail=response.detail)
            self._repo.append_message(run.id, UserMessage(text=nudge, synthetic=True))

    # --- tool turn ------------------------------------------------------------------

    async def _settle_tool_calls(self, run: Run, message_seq: int, time_left: float) -> None:
        """Bring every call of one assistant message to a result, or pause for approval."""
        if breach := limits.check_tool_calls(
            run, self._repo.tool_calls(run.id), self._max_identical_calls
        ):
            self._stop(run, breach)
            return

        approvals = {a.tool_call_id: a for a in self._repo.approvals(run.id)}
        reads: list[tuple[ToolCallRecord, ToolSpec, dict[str, Any]]] = []
        writes: list[tuple[ToolCallRecord, ToolSpec, dict[str, Any], Approval]] = []
        for call in self._repo.tool_calls(run.id, message_seq):
            if call.status.settled:
                continue
            checked = self._registry.validate(call.name, call.arguments)
            if isinstance(checked, ToolError):
                self._settle(run, call, ToolOutcome(ToolCallStatus.FAILED, error=checked))
                continue
            spec, arguments = checked
            approval = approvals.get(call.id)
            if not spec.requires_approval:
                reads.append((call, spec, arguments))
            elif approval is None:
                self._request_approval(run, call, arguments)
            elif approval.status is ApprovalStatus.APPROVED:
                writes.append((call, spec, arguments, approval))
            elif approval.status is ApprovalStatus.REJECTED:
                self._settle(run, call, _rejected(approval))

        await asyncio.gather(
            *(self._execute(run, c, s, a, time_left_s=time_left) for c, s, a in reads)
        )
        for call, spec, arguments, approval in writes:
            if self._repo.get_run(run.id).status is not RunStatus.RUNNING:
                return  # Cancelled after approval but before this write started.
            # The run's deadline does not cut an approved write short; its own timeout does.
            await self._execute(run, call, spec, arguments, approval=approval)

        calls = self._repo.tool_calls(run.id, message_seq)
        if all(call.status.settled for call in calls):
            # One message with every result, in the order the model asked for them.
            self._repo.append_message(
                run.id, ToolResultsMessage(results=[_to_result(call) for call in calls])
            )
        elif self._repo.await_approval(run.id):
            self._emit(run, "run.paused", reason="awaiting_approval")

    def _request_approval(self, run: Run, call: ToolCallRecord, arguments: dict[str, Any]) -> None:
        approval = self._repo.request_approval(call, arguments, self._approval_ttl_s)
        self._emit(
            run,
            "approval.requested",
            approval_id=approval.id,
            call_id=call.id,
            tool=call.name,
            arguments=arguments,
            expires_at=approval.expires_at.isoformat(),
        )

    async def _execute(
        self,
        run: Run,
        call: ToolCallRecord,
        spec: ToolSpec,
        arguments: dict[str, Any],
        *,
        approval: Approval | None = None,
        time_left_s: float | None = None,
    ) -> None:
        self._emit(run, "tool.started", call_id=call.id, tool=call.name, arguments=arguments)
        outcome = await self._executor.execute(
            spec,
            arguments,
            run_id=run.id,
            call_id=call.id,
            approval=approval,
            time_left_s=time_left_s,
            on_event=lambda type_, data: self._emit(run, type_, **data),
        )
        self._settle(run, call, outcome)

    def _settle(self, run: Run, call: ToolCallRecord, outcome: ToolOutcome) -> None:
        self._repo.settle_tool_call(
            call.id,
            outcome.status,
            output=outcome.output,
            error=outcome.error,
            attempts=outcome.attempts,
            latency_ms=outcome.latency_ms,
        )
        self._emit(
            run,
            f"tool.{outcome.status}",
            call_id=call.id,
            tool=call.name,
            attempts=outcome.attempts,
            latency_ms=outcome.latency_ms,
            output=outcome.output,
            error=outcome.error.model_dump(mode="json") if outcome.error else None,
        )

    # --- endings --------------------------------------------------------------------

    def _stop(self, run: Run, breach: limits.Breach) -> None:
        self._finish(run, RunStatus.LIMIT_EXCEEDED, breach.reason, error=breach.message)

    def _finish(
        self,
        run: Run,
        status: RunStatus,
        reason: StopReason,
        *,
        error: str | None = None,
        final_answer: str | None = None,
    ) -> None:
        if self._repo.finish_run(run.id, status, reason, error=error, final_answer=final_answer):
            self._emit(run, "run.finished", status=status, reason=reason, error=error)

    def _emit(self, run: Run, type_: str, *, step: int | None = None, **data: Any) -> None:
        self._tracer.emit(run.id, run.steps if step is None else step, type_, **data)


def _rejected(approval: Approval) -> ToolOutcome:
    reason = f" Reason: {approval.reason}" if approval.reason else ""
    return ToolOutcome(
        ToolCallStatus.REJECTED,
        error=ToolError(
            code=ToolErrorCode.REJECTED_BY_USER,
            message=f"A person rejected this action. It was not performed.{reason}",
        ),
    )


def _to_result(call: ToolCallRecord) -> ToolResult:
    content = call.error.model_dump(mode="json") if call.error else call.output or {}
    return ToolResult(
        call_id=call.id,
        provider_id=call.provider_id,
        name=call.name,
        content=content,
        is_error=call.error is not None,
    )
