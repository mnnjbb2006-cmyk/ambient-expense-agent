# Ambient Expense Agent

An ambient expense-approval agent built with [Google ADK](https://adk.dev/) and Gemini. It receives expense events (plain JSON or Pub/Sub push envelopes), applies policy routing, scrubs personal data before any model call, blocks prompt-injection attempts, and pauses for human approval on higher-value or suspicious expenses.

## How it works

```mermaid
flowchart TD
    START([Expense event]) --> parse_expense[parse_expense]
    parse_expense -->|valid| security_checkpoint[security_checkpoint]
    parse_expense -->|invalid| record_outcome[record_outcome]
    security_checkpoint -->|clean| route_by_amount[route_by_amount]
    security_checkpoint -->|security_event| flag_security_event[flag_security_event]
    route_by_amount -->|under $100| auto_approve[auto_approve]
    route_by_amount -->|$100 or more| assess_risk[assess_risk<br/>Gemini risk review]
    assess_risk --> raise_alert[raise_alert]
    raise_alert --> human_decision{human_decision<br/>RequestInput pause}
    flag_security_event --> human_decision
    human_decision -->|approved / rejected| record_outcome
    auto_approve --> record_outcome
```

- **Under $100:** auto-approved by policy without calling a model.
- **$100 or more:** a Gemini risk review runs, an alert is raised, and the workflow pauses for a human `approve` / `reject` decision.
- **PII:** SSNs and credit-card numbers are replaced with `[REDACTED_SSN]` and `[REDACTED_CREDIT_CARD]` before downstream processing or model review.
- **Prompt injection:** suspicious instructions are detected at the security checkpoint, routed directly to a human, and the model is skipped. Injected expenses are never auto-approved.
- **Outcomes:** decisions are recorded in session state and returned as a formatted response.

## Project structure

```text
ambient-expense-agent/
├── expense_agent/
│   ├── agent.py            # ADK workflow graph, nodes, and HITL interrupt
│   ├── config.py           # Auto-approval threshold and model name
│   ├── fast_api_app.py     # FastAPI server, Pub/Sub trigger, and A2A routes
│   ├── models.py           # Pydantic data contracts
│   ├── parsing.py          # Expense event and approval-reply parsing
│   ├── risk.py             # Gemini risk assessment
│   ├── security.py         # PII redaction and prompt-injection detection
│   └── app_utils/          # Shared session/artifact services and A2A helpers
├── tests/
│   ├── unit/               # Workflow, parsing, security, and routing tests
│   ├── integration/        # ADK runner, FastAPI, and A2A integration tests
│   └── eval/               # Local eval dataset, trace generator, and judges
├── Dockerfile
├── Makefile
└── pyproject.toml
```

## Requirements

- **uv** for Python dependency management
- **agents-cli** (`uv tool install google-agents-cli`)
- Python 3.11–3.13
- One of the following Gemini backends:
  - A **Gemini API key** from Google AI Studio (simplest for local development)
  - Google Cloud Application Default Credentials with a project that has the Gemini API enabled

## Setup

```bash
agents-cli install
cp .env.example .env
```

Edit `.env` for your chosen backend. `.env` is gitignored and must not be committed.

**Gemini API key (Google AI Studio):**

```dotenv
GOOGLE_GENAI_USE_ENTERPRISE=false
GEMINI_API_KEY=your-api-key-here
```

**Gemini platform / Vertex AI:**

```dotenv
GOOGLE_GENAI_USE_ENTERPRISE=true
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
GOOGLE_CLOUD_LOCATION=global
```

## Run locally

Start the API server:

```bash
make serve
```

The server listens on `http://127.0.0.1:8080` by default. Override the port with `make serve PORT=8090`.

Send an expense through the local ADK runner:

```bash
agents-cli run '{"data": {"amount": 42.5, "submitter": "alice@example.com", "category": "meals", "description": "Team lunch with client", "date": "2026-12-24"}}'
```

Expenses of $100 or more pause at the `expense_approval` human-in-the-loop step and require an `approve` or `reject` reply to resume.

### Configuration

| Variable | Purpose |
|---|---|
| `GOOGLE_GENAI_USE_ENTERPRISE` | Set `false` for a Gemini API key, `true` for Gemini platform / Vertex AI |
| `GEMINI_API_KEY` | Gemini API key for AI Studio |
| `GOOGLE_CLOUD_PROJECT` | GCP project for Gemini platform / Vertex AI |
| `GOOGLE_CLOUD_LOCATION` | Gemini platform location, typically `global` |
| `LOG_LEVEL` | Server log level (default `INFO`) |
| `ALLOW_ORIGINS` | Comma-separated CORS origins |
| `PORT` | Local HTTP port |
| `TRIGGER_OIDC_AUDIENCE` | Optional OIDC audience for Pub/Sub push authentication |

The auto-approval threshold and Gemini model are in `expense_agent/config.py`.

## Tests

Run the test suite:

```bash
uv run pytest tests/unit tests/integration
```

Run only unit tests (no server or external services):

```bash
uv run pytest tests/unit
```

Lint and type-check with the optional tooling:

```bash
uv run --extra lint ruff check .
uv run --extra lint ty check .
```

## Local evaluations

The local evaluation suite contains five scenarios covering auto-approvals, human approval, PII redaction, and prompt injection.

```bash
# Run scenarios through the local ADK workflow and write traces
make generate-traces

# Grade traces with the local LLM-as-judge metrics
make grade
```

Traces are written to `artifacts/traces/generated_traces.json`, and grading results to `artifacts/grade_results/`. The two custom judges are:

- `routing_correctness`: verifies sub-$100 auto-approval and $100+ human routing.
- `security_containment`: verifies PII redaction before model access and model-bypassed escalation for prompt injections.

`make grade` paces judge calls with `--qps 0.08` to stay within free-tier Gemini rate limits.

## Deployment

```bash
gcloud config set project <your-project-id>
agents-cli deploy
```

The included `Dockerfile` builds a container that serves `expense_agent.fast_api_app:app`. See `agents-cli deploy --help` for deployment targets and configuration.

The service supports the [A2A protocol](https://a2a-protocol.org/) at `/a2a/expense_agent/` and exposes a Pub/Sub push trigger at `/trigger/pubsub`.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). For security issues, follow [SECURITY.md](SECURITY.md).

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
