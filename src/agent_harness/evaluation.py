"""Runs the scenario dataset against the configured model and checks each result."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from agent_harness.config import Settings
from agent_harness.domain import ApprovalStatus, RunStatus
from agent_harness.service import HarnessService


class Scenario(BaseModel):
    id: str
    objective: str
    decision: Literal["approve", "reject"] | None = None
    max_steps: int | None = None
    expected_status: RunStatus
    #: Tools that must be called at least once.
    expected_tools: list[str]
    expected_incidents: int


@dataclass(frozen=True)
class ScenarioResult:
    scenario: Scenario
    run_id: str
    problems: list[str]
    steps: int
    tokens: int

    @property
    def passed(self) -> bool:
        return not self.problems


def load_scenarios(data_dir: Path) -> list[Scenario]:
    lines = (data_dir / "scenarios.jsonl").read_text(encoding="utf-8").splitlines()
    return [Scenario.model_validate(json.loads(line)) for line in lines if line.strip()]


async def run_scenario(settings: Settings, scenario: Scenario) -> ScenarioResult:
    """Each scenario gets its own temporary database, so incidents never mix."""
    with tempfile.TemporaryDirectory() as folder:
        service = HarnessService(
            settings.model_copy(update={"database_url": f"sqlite:///{folder}/eval.db"})
        )
        run = service.create_run(scenario.objective, max_steps=scenario.max_steps)
        await service.engine.drive(run.id)
        while (run := service.repo.get_run(run.id)).status is RunStatus.AWAITING_APPROVAL:
            for approval in service.repo.approvals(run.id):
                if approval.status is ApprovalStatus.PENDING:
                    service.decide(
                        run.id,
                        approval.id,
                        approve=scenario.decision == "approve",
                        decided_by="evaluator",
                    )
            await service.engine.drive(run.id)

        problems = []
        if run.status is not scenario.expected_status:
            problems.append(f"status {run.status} ({run.error or run.stop_reason})")
        called = {c.name for c in service.repo.tool_calls(run.id)}
        if missing := set(scenario.expected_tools) - called:
            problems.append(f"never called {', '.join(sorted(missing))}")
        created = len(service.incidents.list_incidents())
        if created != scenario.expected_incidents:
            problems.append(f"{created} incidents, expected {scenario.expected_incidents}")
        return ScenarioResult(
            scenario, run.id, problems, run.steps, run.input_tokens + run.output_tokens
        )
