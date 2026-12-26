# Local development commands for the ambient expense agent.
# Override the port with: make playground PORT=8090
PORT ?= 8080

.PHONY: install serve playground

install:
	agents-cli install

serve:
	@echo "Starting ambient expense agent service at http://127.0.0.1:$(PORT)"
	uv run uvicorn expense_agent.fast_api_app:app --host 0.0.0.0 --port $(PORT)

playground: serve
