"""The checks that guarantee every run ends."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from agent_harness.domain import Run, StopReason, ToolCallRecord


@dataclass(frozen=True)
class Breach:
    reason: StopReason
    message: str


def check_before_step(run: Run, active_seconds: float) -> Breach | None:
    if active_seconds >= run.limits.max_seconds:
        return time_limit(run)
    if run.steps >= run.limits.max_steps:
        return Breach(
            StopReason.MAX_STEPS, f"Stopped after {run.steps} steps without a final answer."
        )
    return None


def time_limit(run: Run) -> Breach:
    return Breach(
        StopReason.TIME_LIMIT, f"Stopped after {run.limits.max_seconds:g} seconds of work."
    )


def check_tool_calls(
    run: Run, calls: Sequence[ToolCallRecord], max_identical: int
) -> Breach | None:
    """``calls`` is every call of the run, including the ones about to execute."""
    if len(calls) > run.limits.max_tool_calls:
        return Breach(
            StopReason.MAX_TOOL_CALLS,
            f"The model asked for {len(calls)} tool calls; the limit is "
            f"{run.limits.max_tool_calls}.",
        )
    counts = Counter((c.name, c.fingerprint) for c in calls)
    for (name, _), count in counts.items():
        if count > max_identical:
            return Breach(
                StopReason.REPEATED_TOOL_CALL,
                f"The model called {name} {count} times with the same arguments.",
            )
    return None
