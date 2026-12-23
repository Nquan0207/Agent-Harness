"""What a tool is: a typed handler plus the policy the harness enforces around it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from agent_harness.domain import ToolCallStatus, ToolError, ToolErrorCode


class ToolInput(BaseModel):
    """Base for tool inputs: unknown fields are rejected, strings are trimmed."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolFailure(Exception):
    """Raised by a handler. ``retryable`` marks transient conditions."""

    def __init__(self, code: ToolErrorCode, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class ToolContext:
    run_id: str
    call_id: str
    attempt: int
    #: Same for every attempt of one call, so a retried write cannot duplicate.
    idempotency_key: str


Handler = Callable[[Any, ToolContext], Awaitable[Any]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[ToolInput]
    output_model: type[ToolOutput]
    handler: Handler
    #: True for tools with side effects: they never run without an approved record.
    requires_approval: bool = False

    def json_schema(self) -> dict[str, Any]:
        schema: dict[str, Any] = _strip_titles(self.input_model.model_json_schema())
        return schema


@dataclass(frozen=True)
class ToolOutcome:
    status: ToolCallStatus
    output: dict[str, Any] | None = None
    error: ToolError | None = None
    attempts: int = 0
    latency_ms: float = 0.0


class ToolRegistry:
    def __init__(self, specs: Iterable[ToolSpec]) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            if spec.name in self._specs:
                raise ValueError(f"duplicate tool name: {spec.name}")
            self._specs[spec.name] = spec

    def __iter__(self) -> Iterator[ToolSpec]:
        return iter(self._specs.values())

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def validate(
        self, name: str, arguments: dict[str, Any] | None
    ) -> tuple[ToolSpec, dict[str, Any]] | ToolError:
        """Check a call the model asked for; return normalised arguments or a clear error."""
        spec = self._specs.get(name)
        if spec is None:
            known = ", ".join(sorted(self._specs))
            return ToolError(
                code=ToolErrorCode.UNKNOWN_TOOL,
                message=f"There is no tool named {name!r}. Available tools: {known}.",
            )
        if arguments is None:
            return ToolError(
                code=ToolErrorCode.INVALID_ARGUMENTS, message="Arguments must be a JSON object."
            )
        try:
            parsed = spec.input_model.model_validate(arguments)
        except ValidationError as exc:
            return ToolError(
                code=ToolErrorCode.INVALID_ARGUMENTS, message=describe_validation_error(exc)
            )
        return spec, parsed.model_dump(mode="json")


def describe_validation_error(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or 'value'}: {err['msg']}"
        for err in exc.errors(include_url=False, include_input=False)
    )


def _strip_titles(node: Any) -> Any:
    """Drop pydantic's auto-generated titles, but keep properties that are named 'title'."""
    if isinstance(node, dict):
        return {
            key: _strip_titles(value)
            for key, value in node.items()
            if not (key == "title" and isinstance(value, str))
        }
    if isinstance(node, list):
        return [_strip_titles(item) for item in node]
    return node
