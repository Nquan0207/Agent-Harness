"""Offline stand-in for an LLM, so the project runs without an API key.

It is a fixed policy, not a language model: look up every service the objective names and
search the knowledge base; open an incident if the objective asks for one and something is
unhealthy; then summarise what the tools returned.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Any

from agent_harness.domain import (
    AssistantMessage,
    Message,
    ToolCall,
    ToolResult,
    ToolResultsMessage,
    UserMessage,
)
from agent_harness.llm.base import LLMResponse, Stop
from agent_harness.serialization import to_json
from agent_harness.tools.base import ToolSpec
from agent_harness.tools.service_status import ServiceCatalog

#: English and Vietnamese.
_WANTS_INCIDENT = re.compile(
    r"\b(create|open|raise|file|log|report|tạo|mở|báo)\b[^.?!]*\b(incident|ticket|sự cố)\b",
    re.IGNORECASE,
)
_SEVERITY = {"outage": "critical", "degraded": "high"}


class RuleBasedLLM:
    def __init__(self, catalog: ServiceCatalog) -> None:
        self._catalog = catalog

    async def complete(
        self, *, system: str, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> LLMResponse:
        objective = unicodedata.normalize(
            "NFC", next(m.text for m in history if isinstance(m, UserMessage))
        )
        results = [r for m in history if isinstance(m, ToolResultsMessage) for r in m.results]
        message = self._next(objective, results)
        return LLMResponse(
            Stop.OK,
            message,
            input_tokens=sum(len(m.model_dump_json()) for m in history) // 4,
            output_tokens=len(message.model_dump_json()) // 4,
        )

    def _next(self, objective: str, results: list[ToolResult]) -> AssistantMessage:
        if not results:
            calls = [
                ToolCall(name="get_service_status", arguments={"service_name": name})
                for name in self._catalog.find_in_text(objective)
            ]
            query = objective[:300]
            calls.append(ToolCall(name="search_knowledge_base", arguments={"query": query}))
            return AssistantMessage(text="Gathering evidence first.", tool_calls=calls)

        tried_incident = any(r.name == "create_incident" for r in results)
        unhealthy = [
            r.content
            for r in results
            if r.name == "get_service_status"
            and not r.is_error
            and r.content["status"] in _SEVERITY
        ]
        if unhealthy and not tried_incident and _WANTS_INCIDENT.search(objective):
            return AssistantMessage(
                text="The evidence supports opening an incident.",
                tool_calls=[ToolCall(name="create_incident", arguments=_incident(unhealthy))],
            )
        return AssistantMessage(text="\n".join(_summary(r) for r in results))


def _incident(unhealthy: list[dict[str, Any]]) -> dict[str, Any]:
    worst = next((s for s in unhealthy if s["status"] == "outage"), unhealthy[0])
    names = ", ".join(s["service_name"] for s in unhealthy)
    evidence = " ".join(
        f"{s['service_name']} is in {s['status']}: {s['message']} "
        f"Error rate {s['error_rate_pct']}%, p95 latency {s['p95_latency_ms']} ms."
        for s in unhealthy
    )
    return {
        "title": f"{worst['status'].capitalize()}: {names}"[:120],
        "description": evidence[:4000],
        "severity": _SEVERITY[worst["status"]],
    }


def _summary(result: ToolResult) -> str:
    content = result.content
    if result.is_error:
        return f"- {result.name} failed: {content.get('message', to_json(content))}"
    match result.name:
        case "get_service_status":
            return f"- {content['service_name']}: {content['status']}. {content['message']}"
        case "search_knowledge_base":
            found = "; ".join(f"[{h['id']}] {h['title']}" for h in content["results"])
            return f"- Related documentation: {found or 'nothing matched'}"
        case "create_incident":
            return f"- Incident {content['incident_id']} created ({content['severity']})."
        case _:
            return f"- {result.name}: {to_json(content)}"
