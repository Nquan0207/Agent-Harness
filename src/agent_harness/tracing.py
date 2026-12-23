"""Every event goes to two places: the ``trace_events`` table and a JSON log line."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from agent_harness.storage.repository import Repository

logger = logging.getLogger("agent_harness.trace")


class Tracer:
    def __init__(self, repo: Repository) -> None:
        self._repo = repo

    def emit(self, run_id: str, step: int, type_: str, **data: Any) -> None:
        self._repo.add_event(run_id, step, type_, data)
        logger.info(type_, extra={"trace": {"run_id": run_id, "step": step, **data}})


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            **getattr(record, "trace", {}),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(level: str) -> None:
    """JSON logs on stderr, which keeps CLI output on stdout clean."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("agent_harness")
    root.handlers = [handler]
    root.setLevel(level.upper())
    root.propagate = False
