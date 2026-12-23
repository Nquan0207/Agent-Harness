"""Mock ``get_service_status``: a fixed snapshot of service health."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from agent_harness.domain import ToolErrorCode
from agent_harness.tools.base import ToolContext, ToolFailure, ToolInput, ToolOutput, ToolSpec
from agent_harness.tools.faults import Fault, run_with_fault


class StatusInput(ToolInput):
    service_name: str = Field(
        min_length=2, max_length=80, description="Service identifier, e.g. 'payment-api'."
    )


class StatusOutput(ToolOutput):
    service_name: str
    status: Literal["operational", "degraded", "outage", "maintenance"]
    message: str
    error_rate_pct: float = Field(ge=0, le=100)
    p95_latency_ms: int = Field(ge=0)
    owner_team: str
    last_checked_at: str


class Service(BaseModel):
    status: StatusOutput
    aliases: list[str] = []
    #: Optional fault such as "timeout:1", for demonstrating retries.
    simulate_fault: str | None = None


def normalize(name: str) -> str:
    return "-".join(name.lower().replace("_", " ").replace("-", " ").split())


class ServiceCatalog:
    def __init__(self, services: list[Service]) -> None:
        self._by_name: dict[str, Service] = {}
        for service in services:
            for name in (service.status.service_name, *service.aliases):
                self._by_name[normalize(name)] = service
        self.names = sorted(s.status.service_name for s in services)

    @classmethod
    def load(cls, path: Path) -> ServiceCatalog:
        services = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                services.append(
                    Service(
                        aliases=row.pop("aliases", []),
                        simulate_fault=row.pop("simulate_fault", None),
                        status=row,
                    )
                )
        return cls(services)

    def find_in_text(self, text: str) -> list[str]:
        """Service names mentioned in free text (used by the offline rule-based model)."""
        padded = f"-{'-'.join(''.join(c if c.isalnum() else ' ' for c in text.lower()).split())}-"
        found = {
            service.status.service_name: padded.index(f"-{name}-")
            for name, service in sorted(self._by_name.items(), reverse=True)
            if f"-{name}-" in padded
        }
        return sorted(found, key=lambda name: found[name])

    def spec(self) -> ToolSpec:
        async def lookup(arguments: StatusInput, ctx: ToolContext) -> StatusOutput:
            await asyncio.sleep(0.01)
            service = self._by_name.get(normalize(arguments.service_name))
            if service is None:
                raise ToolFailure(
                    ToolErrorCode.NOT_FOUND,
                    f"Unknown service {arguments.service_name!r}. "
                    f"Known services: {', '.join(self.names)}.",
                )
            return service.status

        async def handler(arguments: StatusInput, ctx: ToolContext) -> StatusOutput:
            service = self._by_name.get(normalize(arguments.service_name))
            fault = service.simulate_fault if service else None
            result: StatusOutput = await run_with_fault(
                Fault.parse(fault) if fault else None, lookup, arguments, ctx
            )
            return result

        return ToolSpec(
            name="get_service_status",
            description=(
                "Get the current health of one service: status, error rate, p95 latency and "
                "owning team. Call it once per service."
            ),
            input_model=StatusInput,
            output_model=StatusOutput,
            handler=handler,
        )
