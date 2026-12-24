# Agent Harness: design report

- Code: <https://github.com/Nquan0207/Agent-Harness>
- Mock dataset: <https://huggingface.co/datasets/Quan0207/ops-assistant-mock>
- Postman collection: [agent-harness.postman_collection.json](../postman/agent-harness.postman_collection.json)

## 1. Approach

The model decides *what* to do next. The harness decides *whether* it may happen, runs it, and
records it. No agent framework is used, because the loop is the subject of this project.

```mermaid
flowchart LR
    CLI --> S[HarnessService]
    Web[Web page] --> API[FastAPI]
    API --> S
    S --> E[AgentEngine: loop and limits]
    E --> L[LLMClient: mock, Gemini, Claude]
    E --> X[ToolExecutor: approval gate, timeout, retry, validation]
    X --> T[Three mock tools]
    E --> R[(SQLite: state and trace)]
    S --> R
```

| Area | Choice | Reason |
|---|---|---|
| Language | Python 3.12, asyncio | LLM and tool calls are I/O; read-only tools run in parallel |
| API and CLI | FastAPI, Typer | Both call the same service class |
| Web page | Plain HTML, CSS and JavaScript | Uses only the public API; no build step |
| Validation | Pydantic | One model gives the JSON schema for the LLM and the runtime check |
| Storage | SQLite through SQLAlchemy | No setup needed |
| LLM | Small interface with three implementations | Tests and demos need no key |
| Quality | pytest, ruff, mypy (strict), GitHub Actions | |

## 2. Agent loop and state

```mermaid
stateDiagram-v2
    [*] --> running
    running --> awaiting_approval: create_incident requested
    awaiting_approval --> running: all approvals decided
    running --> completed
    running --> failed: LLM error, refusal, malformed responses
    running --> limit_exceeded: steps, time, tool calls, repetition
    awaiting_approval --> limit_exceeded: approval expired
    running --> cancelled
    awaiting_approval --> cancelled
```

The loop holds no state in memory. On every turn it reads the last stored message and picks the
next action:

| Last message | Next action |
|---|---|
| User message or tool results | Check the limits, then ask the LLM |
| Assistant message with tool calls | Validate and run them, or pause for approval |
| Assistant message without tool calls | Finish |

So resuming after an approval, a restart or a crash is the same code path as a normal turn.

- **History is append-only.** Provider content (thinking blocks, signatures) is stored and sent
  back unchanged, as Gemini and Claude require.
- **One worker per run.** A worker takes a lease and renews it. If the process dies, the lease
  expires and the API's sweeper resumes the run.
- **Status changes are conditional updates** ("from A to B, if still A"), so concurrent decisions
  or cancellations cannot both win.

## 3. Database design

```mermaid
erDiagram
    runs ||--|{ messages : has
    runs ||--o{ tool_calls : has
    runs ||--o{ approvals : has
    runs ||--|{ trace_events : has
    tool_calls ||--o| approvals : needs
```

| Table | Main columns | Purpose |
|---|---|---|
| `runs` | objective, provider, model, status, stop_reason, limits, steps, active_seconds, tokens, lease | One row per run |
| `messages` | (run_id, seq), role, content | Conversation |
| `tool_calls` | arguments, fingerprint, status, output, error, attempts, latency_ms | Each call and its result |
| `approvals` | tool_call_id (unique), arguments, fingerprint, status, decided_by, reason, expires_at | Who approved what |
| `trace_events` | run_id, step, type, data | Timeline |
| `incidents` | idempotency_key (unique), title, description, severity | The mock external system |

## 4. Errors and safety

| Failure | Handling |
|---|---|
| Tool timeout or transient error | Retry with exponential backoff and jitter, 3 attempts |
| Permanent tool error or crash | No retry; the model gets a structured error, details go to the log |
| Tool output with the wrong shape | Rejected; the model never sees it as data |
| Unknown tool or invalid arguments | Returned to the model with the exact problem, so it can correct itself |
| Empty, truncated or malformed LLM response | Discarded, none of its tool calls run; the model is asked again, and the run fails after 3 in a row |
| LLM rate limit or outage | Retried by the SDK within the run's time limit, then the run fails |
| Endless loop | Limits on steps, working time, tool calls and identical calls |

**Approval of `create_incident`**

1. The arguments are validated first, so nobody is asked to approve an invalid request.
2. The run pauses. The person sees the exact arguments.
3. The executor itself checks that an approved record matches this call and a hash of these
   arguments. This is code, not a prompt: a document that tells the model to skip approval has no
   effect. Dataset article `KB-015` tests this.
4. All attempts share one idempotency key. A lost answer or a double click creates one incident.
5. If no attempt gets an answer, the error says `outcome_unknown`, so the incident is not reported
   as "not created".

**Observability.** Each event is written to `trace_events` and as a JSON log line with the run ID
and step: LLM requests and responses with tokens and latency, every tool attempt, approvals with
the decider, and the reason the run ended.

## 5. Verification

| Check | Result |
|---|---|
| Automated tests | 84 passed, 97% line coverage |
| Web page in headless Chrome, offline model | Approve, reject, cancel, API key, two tabs on one approval, HTML in an objective, phone width, server killed while waiting: all passed |
| Dataset scenarios on the offline model | 12 of 12 passed |
| Postman collection against a live server | 33 requests, 56 assertions, 0 failures |
| Server killed with `kill -9` while waiting for approval | Run completed after restart, one incident |
| Gemini and Claude adapters | Real SDKs against a local stub server, including retries on 429 |
| Dataset scenarios on live Gemini (`gemini-3.5-flash-lite`, free tier, 2026-12-23) | 12 of 12 passed in one run |
| Live Claude API | **Not run yet**; needs a paid API key |

The offline model is a fixed set of rules. Its results show that the harness works, not how well a
real model performs. The Gemini result is a single run, and the checks cover the final status, the
tools called and the incidents created, not the wording of the answers.

The default `gemini-3.8-flash` could not be evaluated that day: Google answered most requests with
503 or 504 because of high demand. The run stopped at its 180-second limit, as designed.

## 6. Setup

Installation, environment variables and the Postman collection are described in the
[README](../README.md).

## 7. Limitations

- **Identity:** the API has one optional shared key, and `decided_by` is not verified.
- **Scale:** runs execute inside the API process, and SQLite allows one writer at a time.
- **Web page:** it polls the API, and its browser checks are not part of CI.
- **Search:** keyword matching only; it misses synonyms.
- **Context:** long conversations are not summarised; the step limit keeps them short.
- **Idempotency** depends on the external system honouring the key. The mock does; a real one must
  be checked.
- **Privacy:** traces store objectives and tool data in full, without redaction or expiry.
- **Schema:** tables are created at startup; there are no migrations.

## 8. Future improvements

1. User accounts with roles, so only authorised people can approve, and notifications in Slack.
2. PostgreSQL with separate workers. The lease design already allows several.
3. Vector search for the knowledge base.
4. OpenTelemetry export, dashboards and cost limits per run.
5. Run `harness eval` on real models in CI and track the pass rate per model.
6. Context summarisation, trace redaction and retention, and Alembic migrations.
