from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import pytest

from agent_harness.config import Settings
from agent_harness.domain import Approval, ApprovalStatus
from agent_harness.llm.scripted import ScriptedLLM, Step
from agent_harness.service import HarnessService

INCIDENT = {
    "title": "Outage: payment-api",
    "description": "payment-api returns 503 for 42.5% of requests.",
    "severity": "critical",
}


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Tests must not depend on the developer's .env file or shell."""
    import os

    for name in list(os.environ):
        if name.upper().startswith("HARNESS_") or name in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    def make(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "database_url": f"sqlite:///{tmp_path}/test.db",
            "tool_timeout_s": 0.1,
            "tool_backoff_base_s": 0.001,
            "sweep_interval_s": 0.05,
            **overrides,
        }
        return Settings(**values)

    return make


@pytest.fixture
def make_service(make_settings: Callable[..., Settings]) -> Callable[..., HarnessService]:
    """A service whose LLM replays ``steps``; with no steps it uses the offline model."""

    def make(
        steps: Iterable[Step] | None = None, *, llm_delay_s: float = 0, **overrides: Any
    ) -> HarnessService:
        settings = make_settings(**overrides)
        if steps is None:
            return HarnessService(settings)
        llm = ScriptedLLM(steps, delay_s=llm_delay_s)
        return HarnessService(settings, llm_for=lambda _provider, _model: llm)

    return make


def pending(service: HarnessService, run_id: str) -> list[Approval]:
    return [a for a in service.repo.approvals(run_id) if a.status is ApprovalStatus.PENDING]


def event_types(service: HarnessService, run_id: str) -> list[str]:
    return [e.type for e in service.repo.events(run_id)]
