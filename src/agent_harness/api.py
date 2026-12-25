"""HTTP API and the web page that uses it. Runs execute in the background; clients poll."""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import Scope

from agent_harness.config import Settings
from agent_harness.domain import (
    Approval,
    ApprovalStatus,
    Run,
    RunLimits,
    RunStatus,
    StopReason,
    ToolCallStatus,
    ToolError,
    TraceEvent,
)
from agent_harness.service import HarnessService
from agent_harness.storage.repository import ConflictError, NotFoundError
from agent_harness.tools.incidents import Incident
from agent_harness.tracing import configure_logging

WEB_DIR = Path(__file__).parent / "web"
#: The page shows text written by a model and has an approve button: allow no inline or foreign
#: scripts, and no framing by another site.
WEB_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-cache",
}


class WebFiles(StaticFiles):
    """Browsers must revalidate, so a new version of the page is never mixed with an old one."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LimitOverrides(Body):
    max_steps: int | None = Field(default=None, gt=0)
    max_seconds: float | None = Field(default=None, gt=0)
    max_tool_calls: int | None = Field(default=None, gt=0)


class CreateRunRequest(Body):
    objective: str = Field(min_length=3, max_length=4000)
    limits: LimitOverrides = LimitOverrides()


class DecisionRequest(Body):
    decision: Literal["approve", "reject"]
    decided_by: str = Field(min_length=1, max_length=100)
    reason: str | None = Field(default=None, max_length=1000)


class ToolCallView(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] | None
    status: ToolCallStatus
    output: dict[str, Any] | None
    error: ToolError | None
    attempts: int
    latency_ms: float | None


class Usage(BaseModel):
    input_tokens: int
    output_tokens: int


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    provider: str
    model: str
    limits: RunLimits = Field(description="Defaults for a run, and the most a request can ask for.")


class RunView(BaseModel):
    id: str
    objective: str
    status: RunStatus
    stop_reason: StopReason | None
    error: str | None
    final_answer: str | None
    provider: str
    model: str
    limits: RunLimits
    steps: int
    active_seconds: float
    usage: Usage
    pending_approvals: list[Approval]
    tool_calls: list[ToolCallView]
    created_at: datetime
    finished_at: datetime | None


class RunSummary(BaseModel):
    id: str
    objective: str
    status: RunStatus
    stop_reason: StopReason | None
    steps: int
    active_seconds: float
    created_at: datetime


def get_service(request: Request) -> HarnessService:
    service: HarnessService = request.app.state.service
    return service


def require_api_key(
    service: Annotated[HarnessService, Depends(get_service)],
    x_api_key: Annotated[str | None, Header()] = None,
) -> None:
    expected = service.settings.api_key
    if expected and not secrets.compare_digest(
        (x_api_key or "").encode(), expected.get_secret_value().encode()
    ):
        raise HTTPException(401, "Missing or wrong X-API-Key header.")


Service = Annotated[HarnessService, Depends(get_service)]


def view(service: HarnessService, run: Run) -> RunView:
    return RunView(
        **run.model_dump(include=RunView.model_fields.keys() & Run.model_fields.keys()),
        usage=Usage(input_tokens=run.input_tokens, output_tokens=run.output_tokens),
        pending_approvals=[
            a for a in service.repo.approvals(run.id) if a.status is ApprovalStatus.PENDING
        ],
        tool_calls=[
            ToolCallView.model_validate(c.model_dump()) for c in service.repo.tool_calls(run.id)
        ],
    )


def create_app(service: HarnessService | None = None) -> FastAPI:
    if service is None:
        settings = Settings()
        configure_logging(settings.log_level)
        service = HarnessService(settings)
    harness = service

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        sweeper = asyncio.create_task(harness.sweep_forever())
        yield
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sweeper
        await harness.shutdown()

    # FastAPI's own documentation pages load their scripts from a CDN and stay blank without it.
    app = FastAPI(
        title="Agent Harness", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.state.service = harness

    @app.exception_handler(NotFoundError)
    async def not_found(_request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ConflictError)
    async def conflict(_request: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/", include_in_schema=False)
    async def web() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", headers=WEB_HEADERS)

    @app.get("/docs", include_in_schema=False)
    async def docs() -> HTMLResponse:
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title="Agent Harness API",
            swagger_js_url="/web/swagger/swagger-ui-bundle.js",
            swagger_css_url="/web/swagger/swagger-ui.css",
            swagger_favicon_url="/web/icon.svg",
        )

    app.mount("/web", WebFiles(directory=WEB_DIR))

    @app.get("/health")
    async def health() -> Health:
        s = harness.settings
        limits = RunLimits(
            max_steps=s.max_steps, max_seconds=s.max_seconds, max_tool_calls=s.max_tool_calls
        )
        return Health(provider=s.llm_provider, model=s.model, limits=limits)

    auth = [Depends(require_api_key)]

    @app.post("/runs", status_code=202, dependencies=auth)
    async def create_run(body: CreateRunRequest, response: Response, service: Service) -> RunView:
        run = service.create_run(body.objective, **body.limits.model_dump())
        service.drive_in_background(run.id)
        response.headers["Location"] = f"/runs/{run.id}"
        return view(service, run)

    @app.get("/runs", dependencies=auth)
    async def list_runs(
        service: Service,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        status: RunStatus | None = None,
    ) -> list[RunSummary]:
        runs = service.repo.list_runs(limit, status)
        return [RunSummary.model_validate(r.model_dump()) for r in runs]

    @app.get("/runs/{run_id}", dependencies=auth)
    async def get_run(
        run_id: str,
        service: Service,
        wait: Annotated[
            float, Query(ge=0, le=60, description="Seconds to wait for the run to pause or end.")
        ] = 0,
    ) -> RunView:
        deadline = time.monotonic() + wait
        run = service.repo.get_run(run_id)
        while run.status is RunStatus.RUNNING and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
            run = service.repo.get_run(run_id)
        return view(service, run)

    @app.get("/runs/{run_id}/trace", dependencies=auth)
    async def get_trace(run_id: str, service: Service) -> list[TraceEvent]:
        service.repo.get_run(run_id)
        return service.repo.events(run_id)

    @app.get("/runs/{run_id}/messages", dependencies=auth)
    async def get_messages(run_id: str, service: Service) -> list[dict[str, Any]]:
        service.repo.get_run(run_id)
        return [
            m.model_dump(mode="json", exclude={"provider_content"})
            for m in service.repo.history(run_id)
        ]

    @app.post("/runs/{run_id}/approvals/{approval_id}", dependencies=auth)
    async def decide(
        run_id: str, approval_id: str, body: DecisionRequest, service: Service
    ) -> Approval:
        approval = service.decide(
            run_id,
            approval_id,
            approve=body.decision == "approve",
            decided_by=body.decided_by,
            reason=body.reason,
        )
        service.drive_in_background(run_id)
        return approval

    @app.post("/runs/{run_id}/cancel", dependencies=auth)
    async def cancel(run_id: str, service: Service) -> RunView:
        return view(service, service.cancel(run_id))

    @app.get("/incidents", dependencies=auth)
    async def list_incidents(service: Service) -> list[Incident]:
        return service.incidents.list_incidents()

    return app
