"""Runs one validated tool call with timeout, retries, output checks and the approval gate."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from agent_harness.domain import (
    Approval,
    ApprovalStatus,
    ToolCallStatus,
    ToolError,
    ToolErrorCode,
    fingerprint,
)
from agent_harness.tools.base import (
    ToolContext,
    ToolFailure,
    ToolOutcome,
    ToolSpec,
    describe_validation_error,
)

logger = logging.getLogger(__name__)

EventSink = Callable[[str, dict[str, Any]], None]


class ApprovalRequiredError(RuntimeError):
    """A side-effecting tool was about to run without a matching approval. Always a bug."""


@dataclass(frozen=True)
class RetryPolicy:
    timeout_s: float
    max_attempts: int
    backoff_base_s: float
    backoff_max_s: float

    def delay(self, attempt: int) -> float:
        """Exponential backoff with full jitter."""
        ceiling = min(self.backoff_max_s, self.backoff_base_s * 2 ** (attempt - 1))
        return random.uniform(0, ceiling)


class ToolExecutor:
    def __init__(self, policy: RetryPolicy) -> None:
        self._policy = policy

    async def execute(
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
        *,
        run_id: str,
        call_id: str,
        approval: Approval | None = None,
        time_left_s: float | None = None,
        on_event: EventSink = lambda _type, _data: None,
    ) -> ToolOutcome:
        """Execute a call. ``time_left_s`` bounds the whole call, retries included."""
        self._check_approval(spec, arguments, call_id, approval)
        started = time.monotonic()
        deadline = None if time_left_s is None else started + time_left_s
        parsed = spec.input_model.model_validate(arguments)
        attempt = 0
        while True:
            attempt += 1
            timeout = self._policy.timeout_s
            if deadline is not None:
                timeout = max(0.0, min(timeout, deadline - time.monotonic()))
            ctx = ToolContext(run_id, call_id, attempt, idempotency_key=f"{run_id}:{call_id}")
            try:
                async with asyncio.timeout(timeout):
                    raw = await spec.handler(parsed, ctx)
                output = spec.output_model.model_validate(
                    raw.model_dump() if hasattr(raw, "model_dump") else raw
                ).model_dump(mode="json")
            except TimeoutError:
                failure = ToolFailure(
                    ToolErrorCode.TIMEOUT, f"No answer within {timeout:.1f}s.", retryable=True
                )
            except ToolFailure as exc:
                failure = exc
            except ValidationError as exc:
                failure = ToolFailure(
                    ToolErrorCode.INVALID_OUTPUT,
                    f"The tool returned data in an unexpected shape: "
                    f"{describe_validation_error(exc)}",
                )
            except Exception as exc:
                # The details go to the log only; the model sees a generic message.
                logger.exception("tool %s crashed", spec.name)
                failure = ToolFailure(
                    ToolErrorCode.INTERNAL, f"The tool crashed ({type(exc).__name__})."
                )
            else:
                return ToolOutcome(
                    ToolCallStatus.SUCCEEDED,
                    output=output,
                    attempts=attempt,
                    latency_ms=_ms_since(started),
                )

            delay = self._policy.delay(attempt)
            will_retry = (
                failure.retryable
                and attempt < self._policy.max_attempts
                and (deadline is None or time.monotonic() + delay < deadline)
            )
            on_event(
                "tool.attempt_failed",
                {
                    "call_id": call_id,
                    "tool": spec.name,
                    "attempt": attempt,
                    "code": failure.code,
                    "message": failure.message,
                    "will_retry": will_retry,
                },
            )
            if will_retry:
                await asyncio.sleep(delay)
                continue
            # A write that failed in any way but a clean refusal may still have happened.
            unknown = spec.requires_approval and failure.code in (
                ToolErrorCode.TIMEOUT,
                ToolErrorCode.INVALID_OUTPUT,
                ToolErrorCode.INTERNAL,
            )
            return ToolOutcome(
                ToolCallStatus.FAILED,
                error=ToolError(
                    code=failure.code, message=failure.message, outcome_unknown=unknown
                ),
                attempts=attempt,
                latency_ms=_ms_since(started),
            )

    @staticmethod
    def _check_approval(
        spec: ToolSpec, arguments: dict[str, Any], call_id: str, approval: Approval | None
    ) -> None:
        if not spec.requires_approval:
            return
        if (
            approval is None
            or approval.status is not ApprovalStatus.APPROVED
            or approval.tool_call_id != call_id
            or approval.fingerprint != fingerprint(spec.name, arguments)
        ):
            raise ApprovalRequiredError(f"{spec.name} has no valid approval for call {call_id}")


def _ms_since(started: float) -> float:
    return round((time.monotonic() - started) * 1000, 1)
