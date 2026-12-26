"""Run eval scenarios through the local ADK workflow and serialize traces.

Usage:
    uv run python tests/eval/generate_traces.py \
        [--dataset tests/eval/datasets/basic-dataset.json] \
        [--output artifacts/traces/generated_traces.json]

Human-in-the-loop pauses (ADK RequestInput) are answered automatically:
clean requests are approved, and prompt-injection security events are rejected.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from expense_agent.agent import APPROVAL_INTERRUPT_ID, app  # noqa: E402

DEFAULT_DATASET = PROJECT_ROOT / "tests/eval/datasets/basic-dataset.json"
DEFAULT_OUTPUT = PROJECT_ROOT / "artifacts/traces/generated_traces.json"


def _json_default(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", exclude_none=True)
    return str(value)


def _node_name(event: Any) -> str | None:
    node_info = getattr(event, "node_info", None)
    if node_info is None:
        return None
    path = (
        node_info.get("path")
        if isinstance(node_info, dict)
        else getattr(node_info, "path", None)
    )
    if not path:
        return None
    return path.rsplit("/", 1)[-1].split("@", 1)[0]


def _event_trace_entries(event: Any) -> list[dict[str, Any]]:
    """Convert one ADK runner event into one or more eval trace events."""
    author = getattr(event, "author", None) or app.name
    entries: list[dict[str, Any]] = []

    content = getattr(event, "content", None)
    if content is not None:
        content_dict = content.model_dump(exclude_none=True, mode="json")
        if content_dict:
            entries.append({"author": author, "content": content_dict})

    actions = getattr(event, "actions", None)
    route = getattr(actions, "route", None) if actions is not None else None
    output = getattr(event, "output", None)
    if output is not None or route is not None:
        payload: dict[str, Any] = {"type": "workflow_node"}
        node = _node_name(event)
        if node:
            payload["node"] = node
        if route is not None:
            payload["route"] = route
        if output is not None:
            payload["output"] = output
        entries.append(
            {
                "author": author,
                "content": {
                    "role": "model",
                    "parts": [
                        {
                            "text": json.dumps(
                                payload,
                                ensure_ascii=False,
                                default=_json_default,
                            )
                        }
                    ],
                },
            }
        )
    return entries


def _is_security_event(events: list[Any]) -> bool:
    for event in events:
        output = getattr(event, "output", None)
        if isinstance(output, dict):
            if output.get("security_event") is True:
                return True
            expense = output.get("expense")
            if isinstance(expense, dict) and expense.get("security_event") is True:
                return True
        content = getattr(event, "content", None)
        if content is None or not content.parts:
            continue
        for part in content.parts:
            function_call = getattr(part, "function_call", None)
            if function_call and function_call.name == "adk_request_input":
                message = (function_call.args or {}).get("message", "")
                if "Security event" in message or "prompt injection" in message.lower():
                    return True
    return False


def _find_interrupt_id(events: list[Any]) -> str | None:
    for event in events:
        content = getattr(event, "content", None)
        if content is None or not content.parts:
            continue
        for part in content.parts:
            function_call = getattr(part, "function_call", None)
            if (
                function_call
                and function_call.name == "adk_request_input"
                and function_call.id
            ):
                return function_call.id
    return None


async def _run_scenario(
    case: dict[str, Any], session_service: InMemorySessionService
) -> dict[str, Any]:
    case_id = case["eval_case_id"]
    prompt = types.Content.model_validate(case["prompt"])
    session = await session_service.create_session(
        app_name=app.name,
        user_id=f"eval-{case_id}",
        session_id=f"session-{case_id}",
    )
    runner = Runner(app=app, session_service=session_service)

    all_events: list[Any] = []
    trace_events: list[dict[str, Any]] = []
    seen_entries: set[str] = set()

    first_phase: list[Any] = []
    async for event in runner.run_async(
        user_id=session.user_id,
        session_id=session.id,
        new_message=prompt,
    ):
        first_phase.append(event)
    all_events.extend(first_phase)

    interrupt_id = _find_interrupt_id(first_phase)
    human_decision: str | None = None
    second_phase: list[Any] = []
    if interrupt_id:
        human_decision = "rejected" if _is_security_event(first_phase) else "approved"
        resume_message = types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        id=interrupt_id,
                        name="adk_request_input",
                        response={"result": human_decision},
                    )
                )
            ],
        )
        async for event in runner.run_async(
            user_id=session.user_id,
            session_id=session.id,
            new_message=resume_message,
        ):
            second_phase.append(event)
        all_events.extend(second_phase)

    def add_events(events: list[Any]) -> None:
        for event in events:
            for entry in _event_trace_entries(event):
                key = json.dumps(entry, sort_keys=True, ensure_ascii=False)
                if key in seen_entries:
                    continue
                seen_entries.add(key)
                trace_events.append(entry)

    # Seed the trace with the original user event.
    trace_events.append(
        {
            "author": "user",
            "content": prompt.model_dump(exclude_none=True, mode="json"),
        }
    )
    add_events(first_phase)
    if interrupt_id and human_decision:
        resume_event = {
            "author": "user",
            "content": {
                "role": "user",
                "parts": [
                    {
                        "function_response": {
                            "id": interrupt_id,
                            "name": "adk_request_input",
                            "response": {"result": human_decision},
                        }
                    }
                ],
            },
        }
        trace_events.append(resume_event)
        add_events(second_phase)

    final_text = ""
    for event in reversed(all_events):
        content = getattr(event, "content", None)
        if content is None or not content.parts:
            continue
        texts = [part.text for part in content.parts if getattr(part, "text", None)]
        if texts:
            final_text = "".join(texts)
            break

    trace_case: dict[str, Any] = {
        "eval_case_id": case_id,
        "prompt": prompt.model_dump(exclude_none=True, mode="json"),
        "agent_data": {
            "agents": {
                app.name: {
                    "agent_id": app.name,
                    "agent_type": "workflow",
                    "description": "Approves incoming expense reports.",
                }
            },
            "turns": [
                {
                    "turn_index": 0,
                    "turn_id": "turn_0",
                    "events": trace_events,
                }
            ],
        },
    }
    if final_text:
        trace_case["responses"] = [
            {
                "response": {
                    "role": "model",
                    "parts": [{"text": final_text}],
                }
            }
        ]
    return trace_case


async def _generate(dataset_path: Path, output_path: Path) -> None:
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = dataset.get("eval_cases", [])
    if not cases:
        raise ValueError(f"No eval_cases found in {dataset_path}")

    session_service = InMemorySessionService()
    trace_cases = []
    for case in cases:
        trace_cases.append(await _run_scenario(case, session_service))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps({"eval_cases": trace_cases}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(trace_cases)} traces to {output_path}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate local eval traces for the ambient expense agent."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help="Input eval dataset JSON.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Output populated traces JSON.",
    )
    args = parser.parse_args()
    asyncio.run(_generate(args.dataset, args.output))


if __name__ == "__main__":
    main()
