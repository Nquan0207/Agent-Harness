"""Provider-neutral domain types shared by every layer."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:20]}"


def fingerprint(tool_name: str, arguments: dict[str, Any]) -> str:
    """Stable hash of a call: used for loop detection and to bind approvals to arguments."""
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(f"{tool_name}\n{canonical}".encode()).hexdigest()


class RunStatus(StrEnum):
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    LIMIT_EXCEEDED = "limit_exceeded"
    CANCELLED = "cancelled"

    @property
    def terminal(self) -> bool:
        return self not in (RunStatus.RUNNING, RunStatus.AWAITING_APPROVAL)


class StopReason(StrEnum):
    FINISHED = "finished"
    MAX_STEPS = "max_steps"
    TIME_LIMIT = "time_limit"
    MAX_TOOL_CALLS = "max_tool_calls"
    REPEATED_TOOL_CALL = "repeated_tool_call"
    APPROVAL_EXPIRED = "approval_expired"
    MALFORMED_RESPONSES = "malformed_responses"
    LLM_REFUSED = "llm_refused"
    LLM_ERROR = "llm_error"
    INTERNAL_ERROR = "internal_error"
    CANCELLED_BY_USER = "cancelled_by_user"


class ToolCallStatus(StrEnum):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"
    SKIPPED = "skipped"

    @property
    def settled(self) -> bool:
        return self not in (ToolCallStatus.PENDING, ToolCallStatus.AWAITING_APPROVAL)


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ToolErrorCode(StrEnum):
    UNKNOWN_TOOL = "unknown_tool"
    INVALID_ARGUMENTS = "invalid_arguments"
    INVALID_OUTPUT = "invalid_output"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    NOT_FOUND = "not_found"
    INTERNAL = "internal"
    REJECTED_BY_USER = "rejected_by_user"


class ToolError(BaseModel):
    code: ToolErrorCode
    message: str
    #: A write timed out or crashed, so it may or may not have taken effect.
    outcome_unknown: bool = False


# --- Conversation history -------------------------------------------------------------


class ToolCall(BaseModel):
    """A tool call requested by the model. ``id`` is ours; ``provider_id`` is the LLM's."""

    id: str = Field(default_factory=lambda: new_id("call"))
    provider_id: str | None = None
    name: str
    #: ``None`` means the model sent something that is not a JSON object.
    arguments: dict[str, Any] | None


class ToolResult(BaseModel):
    call_id: str
    provider_id: str | None = None
    name: str
    content: dict[str, Any]
    is_error: bool = False


class UserMessage(BaseModel):
    role: Literal["user"] = "user"
    text: str
    #: True for corrections written by the harness rather than by the person.
    synthetic: bool = False


class AssistantMessage(BaseModel):
    role: Literal["assistant"] = "assistant"
    text: str = ""
    tool_calls: list[ToolCall] = []
    #: The provider's own content, replayed verbatim (thinking blocks, signatures).
    provider_content: Any = None


class ToolResultsMessage(BaseModel):
    role: Literal["tool"] = "tool"
    results: list[ToolResult]


Message = Annotated[
    UserMessage | AssistantMessage | ToolResultsMessage, Field(discriminator="role")
]


# --- Persisted records ----------------------------------------------------------------


class Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RunLimits(BaseModel):
    max_steps: int
    max_seconds: float
    max_tool_calls: int


class Run(Record):
    id: str
    objective: str
    provider: str
    model: str
    status: RunStatus
    stop_reason: StopReason | None
    error: str | None
    final_answer: str | None
    limits: RunLimits
    steps: int
    malformed_streak: int
    active_seconds: float
    input_tokens: int
    output_tokens: int
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None


class ToolCallRecord(Record):
    id: str
    run_id: str
    message_seq: int
    position: int
    provider_id: str | None
    name: str
    arguments: dict[str, Any] | None
    fingerprint: str
    status: ToolCallStatus
    output: dict[str, Any] | None
    error: ToolError | None
    attempts: int
    latency_ms: float | None


class Approval(Record):
    id: str
    run_id: str
    tool_call_id: str
    tool_name: str
    arguments: dict[str, Any]
    fingerprint: str
    status: ApprovalStatus
    decided_by: str | None
    reason: str | None
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None


class TraceEvent(Record):
    id: int
    run_id: str
    step: int
    type: str
    data: dict[str, Any]
    created_at: datetime
