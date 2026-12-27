# Agent Harness

An operations assistant that searches documentation, checks service health and opens incidents.
The harness around the model owns the loop, the state, the limits and the approval step.

- **Durable:** every step is stored, so a run survives a restart, even while it waits for approval.
- **Safe:** `create_incident` cannot run until a person approves its exact arguments, and a retry
  cannot create a second incident.
- **Bounded:** limits on steps, time, tool calls and repeated calls end every run.
- **Runs without an API key:** an offline rule-based model is the default. Gemini and Claude are
  optional.

Design, database and limitations: [docs/REPORT.md](docs/REPORT.md). Slides:
[agent-harness.pptx](docs/slides/agent-harness.pptx).

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs Python 3.12 if
needed.

```bash
uv sync
uv run harness run "Check payment-api and create an incident if it is down"
```

The run pauses and shows the incident. Answer `y` to create it or `n` to reject it.

| Command | Purpose |
|---|---|
| `harness run "..."` | Run an objective (`--max-steps`, `--max-seconds`, `-v` for JSON logs) |
| `harness trace <run_id>` | Timeline of every LLM call, tool attempt and decision |
| `harness show <run_id>` | Result of a run |
| `harness resume <run_id>` | Continue a paused or interrupted run |
| `harness eval` | Run the 12 dataset scenarios against the configured model |
| `harness serve` | Start the web page and the HTTP API on port 8000 |

Prefix each command with `uv run`.

## Web page

```bash
uv run harness serve        # then open http://127.0.0.1:8000
```

![A run waiting for approval in the web page](docs/web-ui.png)

Start a run, follow each step on a live timeline, approve or reject incidents, and look back at
earlier runs. The page is in English, with a button to switch to Vietnamese (`VI`/`EN`), and has a light and a dark theme. It is plain HTML, CSS and
JavaScript served by the API, so there is nothing to build. If `HARNESS_API_KEY` is set, the page
asks for it.

The design takes ideas, but no code, from [Trigger.dev](https://github.com/triggerdotdev/trigger.dev)
(timeline and step details), [Agent Inbox](https://github.com/langchain-ai/agent-inbox) (approval
queue), [Inngest](https://github.com/inngest/inngest) (run list) and
[AI Elements](https://github.com/vercel/ai-elements) (prompt box and tool states). The bundled fonts
Be Vietnam Pro and JetBrains Mono (OFL 1.1), the Lucide icons (ISC) and Swagger UI 5.36.0
(Apache 2.0, for the API docs page) keep their licences in `src/agent_harness/web/`.

## HTTP API

```bash
uv run harness serve        # interactive docs: http://127.0.0.1:8000/docs
```

| Method and path | Purpose |
|---|---|
| `POST /runs` | Start a run: `{"objective": "...", "limits": {"max_steps": 5}}`; returns 202 |
| `GET /runs/{id}?wait=30` | State of a run; waits up to `wait` seconds for it to pause or end |
| `POST /runs/{id}/approvals/{approval_id}` | `{"decision": "approve", "decided_by": "alice"}` or `reject` |
| `POST /runs/{id}/cancel` | Cancel a run |
| `GET /runs/{id}/trace`, `GET /runs/{id}/messages` | Trace events, conversation |
| `GET /runs`, `GET /incidents`, `GET /health` | Lists and health |

**Postman:** import `postman/agent-harness.postman_collection.json` and run the folders in order.
From a terminal: `npx newman run postman/agent-harness.postman_collection.json`.

## Use a real model

```bash
cp .env.example .env
```

Set the provider and its key in `.env`, then check it with `uv run harness eval --parallel 1`:

| Provider | `HARNESS_LLM_PROVIDER` | Key | Default model |
|---|---|---|---|
| Google Gemini | `gemini` | `GEMINI_API_KEY` | `gemini-3.8-flash` (has a free tier) |
| Anthropic Claude | `anthropic` | `ANTHROPIC_API_KEY` | `claude-opus-5-6` |

Google may use free-tier content to improve its products, so send only mock data there.

If Gemini answers with 503 (high demand), use another model, for example
`HARNESS_LLM_MODEL=gemini-3.5-flash-lite`.

## Environment variables

All are optional. They can also go in `.env`.

| Variable | Default | Meaning |
|---|---|---|
| `HARNESS_LLM_PROVIDER` | `mock` | `mock`, `gemini` or `anthropic` |
| `HARNESS_LLM_MODEL` | per provider | Model ID |
| `GEMINI_API_KEY`, `ANTHROPIC_API_KEY` | | Provider keys |
| `HARNESS_LLM_REQUEST_TIMEOUT_S` | `60` | Timeout of one LLM request |
| `HARNESS_LLM_MAX_RETRIES` | `4` | Retries on 429, 5xx and network errors |
| `HARNESS_MAX_STEPS` | `12` | LLM calls per run |
| `HARNESS_MAX_SECONDS` | `180` | Working time per run, without approval waits |
| `HARNESS_MAX_TOOL_CALLS` | `20` | Tool calls per run |
| `HARNESS_MAX_IDENTICAL_CALLS` | `3` | Same tool with the same arguments |
| `HARNESS_MAX_MALFORMED_RESPONSES` | `3` | Unusable LLM responses in a row |
| `HARNESS_TOOL_TIMEOUT_S` | `5` | Timeout of one tool attempt |
| `HARNESS_TOOL_MAX_ATTEMPTS` | `3` | Attempts per tool call |
| `HARNESS_TOOL_FAULTS` | | Simulated faults, see below |
| `HARNESS_APPROVAL_TTL_S` | `3600` | Time to decide on an approval |
| `HARNESS_DATABASE_URL` | `sqlite:///harness.db` | SQLAlchemy URL |
| `HARNESS_API_KEY` | | If set, the API requires it in `X-API-Key` |
| `HARNESS_LOG_LEVEL` | `INFO` | Log level |

Rarely needed: `HARNESS_LLM_MAX_OUTPUT_TOKENS`, `HARNESS_TOOL_BACKOFF_BASE_S`,
`HARNESS_TOOL_BACKOFF_MAX_S`, `HARNESS_LEASE_TTL_S`, `HARNESS_SWEEP_INTERVAL_S` and
`HARNESS_DATA_DIR`; see `src/agent_harness/config.py`.

## Try the failure paths

```bash
uv run harness run "What is the status of flaky-gateway?"   # times out once, then succeeds
uv run harness run "What is the status of legacy-crm?"      # fails after three attempts
uv run harness run "Check payment-api" --max-steps 1        # hits the step limit

# The incident is created but the answer is lost: the retry must not create another one.
HARNESS_TOOL_FAULTS="create_incident=hang_after:1" \
  uv run harness run "Check payment-api and create an incident if it is down"
```

`HARNESS_TOOL_FAULTS` takes `tool=kind[:attempts]`, separated by commas. Kinds: `timeout`,
`hang_after`, `error`, `fatal`, `bad_output`.

## Test it

```bash
uv run pytest --cov=agent_harness
uv run ruff check . && uv run mypy
```

| Topic | File |
|---|---|
| Success, malformed responses, limits | `tests/test_loop.py` |
| Approval, rejection, expiry, no duplicates, prompt injection | `tests/test_approval.py` |
| Validation, timeouts, retries | `tests/test_tools.py` |
| Restart, crashed and competing workers | `tests/test_recovery.py` |
| Gemini and Claude translation | `tests/test_llm_adapters.py` |
| API, web page and CLI | `tests/test_api.py`, `tests/test_cli.py` |

## Mock data

The files are in `src/agent_harness/data/` and published at
<https://huggingface.co/datasets/Quan0207/ops-assistant-mock>. To publish a new version, run
`hf auth login` and then `scripts/publish_dataset.sh`.
