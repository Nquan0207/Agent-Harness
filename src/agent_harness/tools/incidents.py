"""Mock ``create_incident``: the only tool with a side effect."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Literal, Protocol

from pydantic import Field

from agent_harness.tools.base import ToolContext, ToolInput, ToolOutput, ToolSpec

Severity = Literal["low", "medium", "high", "critical"]


class CreateIncidentInput(ToolInput):
    title: str = Field(min_length=5, max_length=120, description="One-line summary.")
    description: str = Field(
        min_length=10,
        max_length=4000,
        description="Impact, evidence gathered (error rate, latency) and suggested next steps.",
    )
    severity: Severity = Field(description="Follow the severity policy in the knowledge base.")


class Incident(ToolOutput):
    incident_id: str
    status: Literal["open"]
    title: str
    severity: Severity
    created_at: datetime


class IncidentSystem(Protocol):
    """The external system. It must return the same incident for a repeated key."""

    def create_incident(
        self, *, idempotency_key: str, title: str, description: str, severity: str
    ) -> Incident: ...


def incident_spec(system: IncidentSystem) -> ToolSpec:
    async def handler(arguments: CreateIncidentInput, ctx: ToolContext) -> Incident:
        await asyncio.sleep(0.01)
        return system.create_incident(
            idempotency_key=ctx.idempotency_key,
            title=arguments.title,
            description=arguments.description,
            severity=arguments.severity,
        )

    return ToolSpec(
        name="create_incident",
        description=(
            "Create an incident in the external incident system. This notifies people. The "
            "harness pauses and asks a person to approve the exact arguments first, so call "
            "this directly instead of asking for permission in text."
        ),
        input_model=CreateIncidentInput,
        output_model=Incident,
        handler=handler,
        requires_approval=True,
    )
