# Contributing

Thanks for your interest in improving the Ambient Expense Agent.

## Development setup

1. Install [uv](https://docs.astral.sh/uv/) and `agents-cli` (`uv tool install google-agents-cli`).
2. Install dependencies:

   ```bash
   agents-cli install
   ```

3. Copy `.env.example` to `.env` and configure a Gemini API key or Google Cloud project. Never commit `.env`.
4. Install optional lint tooling:

   ```bash
   uv sync --extra lint
   ```

## Before opening a pull request

Run the unit tests and lint checks:

```bash
uv run pytest tests/unit
uv run ruff check .
```

For changes to workflow routing, security handling, or the evaluation suite, also run:

```bash
make generate-traces
make grade
```

Integration tests (`uv run pytest tests/integration`) start a local FastAPI server and should also pass when a Gemini backend is configured.

## Pull request guidelines

- Keep changes focused and update tests for behavior changes.
- Do not commit secrets, `.env`, generated traces, or grading artifacts.
- Describe the user-visible change and the tests you ran in the PR description.
- Follow the existing Python style and type conventions.
