"""All reads and writes of harness state.

Every status change is a conditional UPDATE ("move from A to B, if still in A"), so two
processes that race on one run or one approval cannot both win.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy import Engine, create_engine, event, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from agent_harness.domain import (
    Approval,
    ApprovalStatus,
    AssistantMessage,
    Message,
    Run,
    RunLimits,
    RunStatus,
    StopReason,
    ToolCallRecord,
    ToolCallStatus,
    ToolError,
    TraceEvent,
    UserMessage,
    fingerprint,
    new_id,
    utcnow,
)
from agent_harness.storage.models import (
    ApprovalRow,
    Base,
    IncidentRow,
    MessageRow,
    RunRow,
    ToolCallRow,
    TraceEventRow,
)
from agent_harness.tools.incidents import Incident

_MESSAGE: TypeAdapter[Message] = TypeAdapter(Message)


class NotFoundError(LookupError):
    pass


class ConflictError(RuntimeError):
    """The record is no longer in a state that allows this change."""


def create_db(url: str) -> sessionmaker[Session]:
    engine: Engine = create_engine(url)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _pragmas(connection: Any, _record: Any) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


class Repository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    # --- runs ---------------------------------------------------------------------

    def create_run(self, objective: str, provider: str, model: str, limits: RunLimits) -> Run:
        row = RunRow(
            id=new_id("run"),
            objective=objective,
            provider=provider,
            model=model,
            status=RunStatus.RUNNING,
            limits=limits.model_dump(),
        )
        message = UserMessage(text=objective)
        with self._sessions.begin() as db:
            db.add(row)
            db.flush()
            db.add(
                MessageRow(run_id=row.id, seq=0, role=message.role, content=message.model_dump())
            )
        return Run.model_validate(row)

    def get_run(self, run_id: str) -> Run:
        with self._sessions() as db:
            row = db.get(RunRow, run_id)
            if row is None:
                raise NotFoundError(f"run {run_id} not found")
            return Run.model_validate(row)

    def list_runs(self, limit: int = 20, status: RunStatus | None = None) -> list[Run]:
        query = select(RunRow).order_by(RunRow.created_at.desc()).limit(limit)
        if status:
            query = query.where(RunRow.status == status)
        with self._sessions() as db:
            return [Run.model_validate(r) for r in db.scalars(query)]

    def save_active_seconds(self, run_id: str, seconds: float) -> None:
        with self._sessions.begin() as db:
            db.execute(update(RunRow).where(RunRow.id == run_id).values(active_seconds=seconds))

    def record_step(
        self, run_id: str, *, input_tokens: int, output_tokens: int, malformed: bool
    ) -> None:
        with self._sessions.begin() as db:
            db.execute(
                update(RunRow)
                .where(RunRow.id == run_id)
                .values(
                    steps=RunRow.steps + 1,
                    input_tokens=RunRow.input_tokens + input_tokens,
                    output_tokens=RunRow.output_tokens + output_tokens,
                    malformed_streak=RunRow.malformed_streak + 1 if malformed else 0,
                )
            )

    def await_approval(self, run_id: str) -> bool:
        """Pause the run, unless every approval was already decided in the meantime."""
        pending = exists().where(
            ApprovalRow.run_id == run_id, ApprovalRow.status == ApprovalStatus.PENDING
        )
        with self._sessions.begin() as db:
            result = db.execute(
                update(RunRow)
                .where(RunRow.id == run_id, RunRow.status == RunStatus.RUNNING, pending)
                .values(status=RunStatus.AWAITING_APPROVAL)
            )
            return _changed(result)

    def finish_run(
        self,
        run_id: str,
        status: RunStatus,
        reason: StopReason,
        *,
        error: str | None = None,
        final_answer: str | None = None,
    ) -> bool:
        """Move a live run to a terminal state and close everything it left open."""
        live = [RunStatus.RUNNING, RunStatus.AWAITING_APPROVAL]
        with self._sessions.begin() as db:
            moved = _move_run(
                db,
                run_id,
                live,
                status,
                stop_reason=reason,
                error=error,
                final_answer=final_answer,
                finished_at=utcnow(),
            )
            if moved:
                db.execute(
                    update(ApprovalRow)
                    .where(
                        ApprovalRow.run_id == run_id, ApprovalRow.status == ApprovalStatus.PENDING
                    )
                    .values(status=ApprovalStatus.CANCELLED)
                )
                db.execute(
                    update(ToolCallRow)
                    .where(
                        ToolCallRow.run_id == run_id,
                        ToolCallRow.status.in_(
                            [ToolCallStatus.PENDING, ToolCallStatus.AWAITING_APPROVAL]
                        ),
                    )
                    .values(status=ToolCallStatus.SKIPPED)
                )
            return moved

    # --- leases: at most one worker drives a run ------------------------------------

    def acquire_lease(self, run_id: str, owner: str, ttl_s: float) -> bool:
        now = utcnow()
        with self._sessions.begin() as db:
            result = db.execute(
                update(RunRow)
                .where(
                    RunRow.id == run_id,
                    RunRow.status == RunStatus.RUNNING,
                    or_(
                        RunRow.lease_owner.is_(None),
                        RunRow.lease_owner == owner,
                        RunRow.lease_expires_at < now,
                    ),
                )
                .values(lease_owner=owner, lease_expires_at=now + timedelta(seconds=ttl_s))
            )
            return _changed(result)

    def renew_lease(self, run_id: str, owner: str, ttl_s: float) -> bool:
        with self._sessions.begin() as db:
            result = db.execute(
                update(RunRow)
                .where(RunRow.id == run_id, RunRow.lease_owner == owner)
                .values(lease_expires_at=utcnow() + timedelta(seconds=ttl_s))
            )
            return _changed(result)

    def release_lease(self, run_id: str, owner: str) -> None:
        with self._sessions.begin() as db:
            db.execute(
                update(RunRow)
                .where(RunRow.id == run_id, RunRow.lease_owner == owner)
                .values(lease_owner=None, lease_expires_at=None)
            )

    def orphaned_runs(self, idle_s: float) -> list[str]:
        """Runs that should be progressing but that no worker holds (e.g. after a crash)."""
        now = utcnow()
        idle_since = now - timedelta(seconds=idle_s)
        query = select(RunRow.id).where(
            RunRow.status == RunStatus.RUNNING,
            or_(
                RunRow.lease_expires_at < now,
                RunRow.lease_owner.is_(None) & (RunRow.updated_at < idle_since),
            ),
        )
        with self._sessions() as db:
            return list(db.scalars(query))

    # --- history --------------------------------------------------------------------

    def history(self, run_id: str) -> list[Message]:
        query = select(MessageRow.content).where(MessageRow.run_id == run_id)
        with self._sessions() as db:
            rows = db.scalars(query.order_by(MessageRow.seq))
            return [_MESSAGE.validate_python(content) for content in rows]

    def append_message(self, run_id: str, message: Message) -> int:
        """Append a message; an assistant message also opens a row per tool call."""
        with self._sessions.begin() as db:
            seq = db.scalar(select(func.count()).where(MessageRow.run_id == run_id)) or 0
            db.add(
                MessageRow(
                    run_id=run_id,
                    seq=seq,
                    role=message.role,
                    content=message.model_dump(mode="json"),
                )
            )
            if isinstance(message, AssistantMessage):
                for position, call in enumerate(message.tool_calls):
                    db.add(
                        ToolCallRow(
                            id=call.id,
                            run_id=run_id,
                            message_seq=seq,
                            position=position,
                            provider_id=call.provider_id,
                            name=call.name,
                            arguments=call.arguments,
                            fingerprint=fingerprint(call.name, call.arguments or {}),
                            status=ToolCallStatus.PENDING,
                        )
                    )
            return seq

    # --- tool calls -----------------------------------------------------------------

    def tool_calls(self, run_id: str, message_seq: int | None = None) -> list[ToolCallRecord]:
        query = select(ToolCallRow).where(ToolCallRow.run_id == run_id)
        if message_seq is not None:
            query = query.where(ToolCallRow.message_seq == message_seq)
        query = query.order_by(ToolCallRow.message_seq, ToolCallRow.position)
        with self._sessions() as db:
            return [ToolCallRecord.model_validate(r) for r in db.scalars(query)]

    def settle_tool_call(
        self,
        call_id: str,
        status: ToolCallStatus,
        *,
        output: dict[str, Any] | None = None,
        error: ToolError | None = None,
        attempts: int = 0,
        latency_ms: float | None = None,
    ) -> None:
        # SKIPPED is included: a run cancelled mid-call must still show what really happened.
        open_ = [ToolCallStatus.PENDING, ToolCallStatus.AWAITING_APPROVAL, ToolCallStatus.SKIPPED]
        with self._sessions.begin() as db:
            db.execute(
                update(ToolCallRow)
                .where(ToolCallRow.id == call_id, ToolCallRow.status.in_(open_))
                .values(
                    status=status,
                    output=output,
                    error=error.model_dump(mode="json") if error else None,
                    attempts=attempts,
                    latency_ms=latency_ms,
                )
            )

    # --- approvals --------------------------------------------------------------------

    def request_approval(
        self, call: ToolCallRecord, arguments: dict[str, Any], ttl_s: float
    ) -> Approval:
        now = utcnow()
        row = ApprovalRow(
            id=new_id("apr"),
            run_id=call.run_id,
            tool_call_id=call.id,
            tool_name=call.name,
            arguments=arguments,
            fingerprint=fingerprint(call.name, arguments),
            status=ApprovalStatus.PENDING,
            created_at=now,
            expires_at=now + timedelta(seconds=ttl_s),
        )
        with self._sessions.begin() as db:
            db.add(row)
            db.execute(
                update(ToolCallRow)
                .where(ToolCallRow.id == call.id)
                .values(status=ToolCallStatus.AWAITING_APPROVAL)
            )
        return Approval.model_validate(row)

    def approvals(self, run_id: str) -> list[Approval]:
        query = select(ApprovalRow).where(ApprovalRow.run_id == run_id)
        with self._sessions() as db:
            rows = db.scalars(query.order_by(ApprovalRow.created_at, ApprovalRow.id))
            return [Approval.model_validate(r) for r in rows]

    def decide_approval(
        self, run_id: str, approval_id: str, *, approve: bool, decided_by: str, reason: str | None
    ) -> tuple[Approval, bool]:
        """Record a decision. Returns the approval and whether this call changed it.

        The run moves back to RUNNING in the same transaction once nothing is pending.
        Repeating the same decision is harmless; contradicting one is a conflict.
        """
        wanted = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
        now = utcnow()
        with self._sessions.begin() as db:
            changed = _changed(
                db.execute(
                    update(ApprovalRow)
                    .where(
                        ApprovalRow.id == approval_id,
                        ApprovalRow.run_id == run_id,
                        ApprovalRow.status == ApprovalStatus.PENDING,
                        ApprovalRow.expires_at > now,
                    )
                    .values(status=wanted, decided_by=decided_by, reason=reason, decided_at=now)
                )
            )
            row = db.get(ApprovalRow, approval_id)
            if row is None or row.run_id != run_id:
                raise NotFoundError(f"approval {approval_id} not found for run {run_id}")
            if not changed and row.status != wanted:
                state = "expired" if row.status == ApprovalStatus.PENDING else row.status
                raise ConflictError(f"approval {approval_id} is already {state}")
            if changed:
                pending = db.scalar(
                    select(func.count()).where(
                        ApprovalRow.run_id == run_id, ApprovalRow.status == ApprovalStatus.PENDING
                    )
                )
                if not pending:
                    _move_run(db, run_id, [RunStatus.AWAITING_APPROVAL], RunStatus.RUNNING)
            return Approval.model_validate(row), changed

    def expire_approvals(self) -> list[str]:
        """Mark overdue approvals as expired; return paused runs that hold an expired one."""
        with self._sessions.begin() as db:
            db.execute(
                update(ApprovalRow)
                .where(
                    ApprovalRow.status == ApprovalStatus.PENDING,
                    ApprovalRow.expires_at <= utcnow(),
                )
                .values(status=ApprovalStatus.EXPIRED)
            )
            query = (
                select(ApprovalRow.run_id)
                .join(RunRow, RunRow.id == ApprovalRow.run_id)
                .where(
                    ApprovalRow.status == ApprovalStatus.EXPIRED,
                    RunRow.status == RunStatus.AWAITING_APPROVAL,
                )
                .distinct()
            )
            return list(db.scalars(query))

    # --- trace ------------------------------------------------------------------------

    def add_event(self, run_id: str, step: int, type_: str, data: dict[str, Any]) -> None:
        with self._sessions.begin() as db:
            db.add(TraceEventRow(run_id=run_id, step=step, type=type_, data=data))

    def events(self, run_id: str) -> list[TraceEvent]:
        query = select(TraceEventRow).where(TraceEventRow.run_id == run_id)
        with self._sessions() as db:
            return [
                TraceEvent.model_validate(r) for r in db.scalars(query.order_by(TraceEventRow.id))
            ]


class SqlIncidentSystem:
    """The mock external incident system, kept in its own table."""

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def create_incident(
        self, *, idempotency_key: str, title: str, description: str, severity: str
    ) -> Incident:
        try:
            with self._sessions.begin() as db:
                db.add(
                    IncidentRow(
                        id=new_id("inc"),
                        idempotency_key=idempotency_key,
                        title=title,
                        description=description,
                        severity=severity,
                    )
                )
        except IntegrityError:
            pass  # Same key: fall through and return the incident created the first time.
        with self._sessions() as db:
            row = db.scalars(
                select(IncidentRow).where(IncidentRow.idempotency_key == idempotency_key)
            ).one()
            return _incident(row)

    def list_incidents(self, limit: int = 50) -> list[Incident]:
        query = select(IncidentRow).order_by(IncidentRow.created_at.desc()).limit(limit)
        with self._sessions() as db:
            return [_incident(r) for r in db.scalars(query)]


def _incident(row: IncidentRow) -> Incident:
    return Incident.model_validate(
        {
            "incident_id": row.id,
            "status": "open",
            "title": row.title,
            "severity": row.severity,
            "created_at": row.created_at,
        }
    )


def _move_run(
    db: Session, run_id: str, sources: Sequence[RunStatus], target: RunStatus, **values: Any
) -> bool:
    result = db.execute(
        update(RunRow)
        .where(RunRow.id == run_id, RunRow.status.in_(sources))
        .values(status=target, updated_at=utcnow(), **values)
    )
    return _changed(result)


def _changed(result: Any) -> bool:
    return bool(result.rowcount)
