from __future__ import annotations

import pytest
from typer.testing import CliRunner

from agent_harness import cli
from agent_harness.evaluation import load_scenarios, run_scenario

OBJECTIVE = "Check payment-api and create an incident if it is down"


def invoke(*args, **kwargs):
    return CliRunner().invoke(cli.app, list(args), **kwargs)


def test_run_show_and_trace():
    result = invoke("run", "What is the severity policy?")
    assert result.exit_code == 0, result.output
    assert "KB-001" in result.output
    run_id = next(w for w in result.output.split() if w.startswith("run_"))
    assert "KB-001" in invoke("show", run_id).output
    assert "run.finished" in invoke("trace", run_id).output


def test_without_a_terminal_the_run_waits_for_approval():
    result = invoke("run", OBJECTIVE)
    assert result.exit_code == cli.EXIT_AWAITING_APPROVAL
    assert "harness resume run_" in result.output


@pytest.mark.parametrize(("answers", "expected"), [("y\n", "created"), ("n\nknown\n", "known")])
def test_approval_prompt(monkeypatch, answers, expected):
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    result = invoke("run", OBJECTIVE, input=answers)
    assert result.exit_code == 0, result.output
    assert expected in result.output


def test_unknown_run():
    result = invoke("show", "run_missing")
    assert result.exit_code == 1
    assert "not found" in result.output


@pytest.mark.parametrize("scenario_id", ["incident-approved", "prompt-injection", "tool-failure"])
async def test_scenarios_pass_offline(make_settings, scenario_id):
    settings = make_settings()
    [scenario] = [s for s in load_scenarios(settings.data_dir) if s.id == scenario_id]
    result = await run_scenario(settings, scenario)
    assert result.passed, result.problems
