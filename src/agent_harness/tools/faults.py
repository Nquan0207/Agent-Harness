"""Fault injection, so failure paths can be demonstrated and tested on demand."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from agent_harness.domain import ToolErrorCode
from agent_harness.tools.base import Handler, ToolContext, ToolFailure, ToolSpec

_FOREVER_S = 3600


class FaultKind(StrEnum):
    TIMEOUT = "timeout"  # hangs before doing anything
    HANG_AFTER = "hang_after"  # does the work, then never answers
    ERROR = "error"  # transient, retryable
    FATAL = "fatal"  # permanent, not retryable
    BAD_OUTPUT = "bad_output"  # answers with the wrong shape


@dataclass(frozen=True)
class Fault:
    kind: FaultKind
    #: Applies to the first N attempts of each call; ``None`` means every attempt.
    attempts: int | None = None

    def applies(self, attempt: int) -> bool:
        return self.attempts is None or attempt <= self.attempts

    @classmethod
    def parse(cls, text: str) -> Fault:
        kind, _, attempts = text.strip().partition(":")
        return cls(FaultKind(kind), int(attempts) if attempts else None)


def parse_fault_plan(text: str) -> dict[str, Fault]:
    """Parse ``"tool=kind[:attempts],..."``."""
    plan: dict[str, Fault] = {}
    for item in filter(None, (part.strip() for part in text.split(","))):
        name, sep, fault = item.partition("=")
        if not sep:
            raise ValueError(f"invalid fault {item!r}; expected tool=kind[:attempts]")
        plan[name.strip()] = Fault.parse(fault)
    return plan


async def run_with_fault(
    fault: Fault | None, handler: Handler, arguments: Any, ctx: ToolContext
) -> Any:
    if fault is None or not fault.applies(ctx.attempt):
        return await handler(arguments, ctx)
    match fault.kind:
        case FaultKind.TIMEOUT:
            await asyncio.sleep(_FOREVER_S)
        case FaultKind.HANG_AFTER:
            await handler(arguments, ctx)
            await asyncio.sleep(_FOREVER_S)
        case FaultKind.ERROR:
            raise ToolFailure(
                ToolErrorCode.UNAVAILABLE, "Upstream returned 503 (simulated).", retryable=True
            )
        case FaultKind.FATAL:
            raise ToolFailure(ToolErrorCode.INTERNAL, "Upstream returned 500 (simulated).")
        case FaultKind.BAD_OUTPUT:
            return {"unexpected": "shape"}


def with_faults(spec: ToolSpec, plan: Mapping[str, Fault]) -> ToolSpec:
    fault = plan.get(spec.name)
    if fault is None:
        return spec
    inner = spec.handler

    async def handler(arguments: Any, ctx: ToolContext) -> Any:
        return await run_with_fault(fault, inner, arguments, ctx)

    return ToolSpec(
        name=spec.name,
        description=spec.description,
        input_model=spec.input_model,
        output_model=spec.output_model,
        handler=handler,
        requires_approval=spec.requires_approval,
    )
