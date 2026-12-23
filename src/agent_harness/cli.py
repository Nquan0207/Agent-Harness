"""Command line interface."""

from __future__ import annotations

import asyncio
import getpass
import json
import sys
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from agent_harness.config import Settings
from agent_harness.domain import Approval, ApprovalStatus, Run, RunStatus
from agent_harness.evaluation import Scenario, load_scenarios, run_scenario
from agent_harness.service import HarnessService
from agent_harness.storage.repository import ConflictError, NotFoundError
from agent_harness.tracing import configure_logging

app = typer.Typer(no_args_is_help=True, help="Agent harness for an operations assistant.")
out = Console()

EXIT_FAILED = 1
EXIT_AWAITING_APPROVAL = 3

Verbose = Annotated[bool, typer.Option("--verbose", "-v", help="Write JSON logs to stderr.")]


def _service(verbose: bool = False) -> HarnessService:
    settings = Settings()
    configure_logging(settings.log_level if verbose else "ERROR")
    return HarnessService(settings)


@app.command()
def run(
    objective: Annotated[str, typer.Argument(help="What the assistant should do.")],
    max_steps: Annotated[int | None, typer.Option(min=1)] = None,
    max_seconds: Annotated[float | None, typer.Option(min=0.001)] = None,
    verbose: Verbose = False,
) -> None:
    """Run an objective, asking for approval in the terminal when one is needed."""
    service = _service(verbose)
    created = service.create_run(objective, max_steps=max_steps, max_seconds=max_seconds)
    out.print(f"Run [bold]{created.id}[/] on {created.provider}/{created.model}")
    asyncio.run(_drive(service, created.id))


@app.command()
def resume(run_id: str, verbose: Verbose = False) -> None:
    """Continue a run that is waiting for approval or was interrupted."""
    with _friendly_errors():
        service = _service(verbose)
        service.repo.get_run(run_id)
        asyncio.run(_drive(service, run_id))


@app.command()
def show(run_id: str) -> None:
    """Show the result of a run."""
    with _friendly_errors():
        service = _service()
        _print_result(service, service.repo.get_run(run_id))


@app.command()
def trace(run_id: str) -> None:
    """Show the timeline of a run."""
    with _friendly_errors():
        service = _service()
        first = service.repo.get_run(run_id).created_at
        table = Table("Time", "Step", "Event", "Details", show_lines=False)
        for event in service.repo.events(run_id):
            details = json.dumps(event.data, ensure_ascii=False)
            table.add_row(
                f"+{max(0.0, (event.created_at - first).total_seconds()):.2f}s",
                str(event.step),
                event.type,
                escape(details if len(details) <= 160 else details[:157] + "..."),
            )
        out.print(table)


@app.command("eval")
def evaluate(
    only: Annotated[str | None, typer.Option(help="Run a single scenario by ID.")] = None,
    parallel: Annotated[
        int, typer.Option(min=1, help="Scenarios at once. Use 1 on a rate-limited free tier.")
    ] = 6,
) -> None:
    """Run the scenario dataset against the configured model."""
    settings = Settings()
    configure_logging("ERROR")
    scenarios = [s for s in load_scenarios(settings.data_dir) if only in (None, s.id)]
    if not scenarios:
        raise typer.BadParameter(f"no scenario named {only!r}")
    out.print(f"{len(scenarios)} scenarios on {settings.llm_provider}/{settings.model}")

    async def run_all() -> int:
        slots = asyncio.Semaphore(parallel)

        async def run_one(scenario: Scenario) -> bool:
            async with slots:
                result = await run_scenario(settings, scenario)
            mark = "[green]PASS[/]" if result.passed else "[red]FAIL[/]"
            detail = escape("; ".join(result.problems))
            out.print(
                f"{mark} {scenario.id}  {result.steps} steps, {result.tokens} tokens  {detail}"
            )
            return result.passed

        return sum(await asyncio.gather(*map(run_one, scenarios)))

    passed = asyncio.run(run_all())
    out.print(f"[bold]{passed}/{len(scenarios)} passed[/]")
    if passed < len(scenarios):
        raise typer.Exit(EXIT_FAILED)


@app.command()
def serve(
    host: str = "127.0.0.1",
    port: int = 8000,
) -> None:
    """Start the HTTP API."""
    import uvicorn

    uvicorn.run("agent_harness.api:create_app", factory=True, host=host, port=port)


async def _drive(service: HarnessService, run_id: str) -> None:
    while True:
        service.sweep_approvals()
        await service.engine.drive(run_id)
        current = service.repo.get_run(run_id)
        if current.status is not RunStatus.AWAITING_APPROVAL:
            break
        if not _interactive():
            out.print(f"Approval needed. Continue with: harness resume {run_id}")
            raise typer.Exit(EXIT_AWAITING_APPROVAL)
        for approval in service.repo.approvals(run_id):
            if approval.status is ApprovalStatus.PENDING:
                _ask(service, approval)
    _print_result(service, current)
    if current.status is not RunStatus.COMPLETED:
        raise typer.Exit(EXIT_FAILED)


def _interactive() -> bool:
    return sys.stdin.isatty()


def _ask(service: HarnessService, approval: Approval) -> None:
    body = "\n".join(f"[bold]{k}[/]: {escape(str(v))}" for k, v in approval.arguments.items())
    out.print(Panel(body, title=f"Approve {approval.tool_name}?", border_style="yellow"))
    approve = typer.confirm("Create it?", default=False)
    reason = None if approve else typer.prompt("Reason", default="", show_default=False) or None
    with _friendly_errors():
        service.decide(
            approval.run_id,
            approval.id,
            approve=approve,
            decided_by=getpass.getuser(),
            reason=reason,
        )


def _print_result(service: HarnessService, run: Run) -> None:
    colour = "green" if run.status is RunStatus.COMPLETED else "red"
    out.print(
        Panel(
            escape(run.final_answer or run.error or "No answer yet."),
            title=f"{run.status} ({run.stop_reason or 'in progress'})",
            border_style=colour,
        )
    )
    calls = service.repo.tool_calls(run.id)
    out.print(
        f"{run.steps} steps, {len(calls)} tool calls, "
        f"{run.input_tokens + run.output_tokens} tokens, {run.active_seconds:.1f}s. "
        f"Timeline: harness trace {run.id}"
    )


class _friendly_errors:
    def __enter__(self) -> None: ...

    def __exit__(self, _type: object, exc: BaseException | None, _tb: object) -> None:
        if isinstance(exc, (NotFoundError, ConflictError)):
            out.print(f"[red]{escape(str(exc))}[/]")
            raise typer.Exit(EXIT_FAILED) from exc


if __name__ == "__main__":
    app()
