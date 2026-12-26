"""Local LLM-as-judge for routing correctness (see eval_config.yaml)."""

import json
import threading
import time
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel

_local = threading.local()


class _Verdict(BaseModel):
    score: int  # 1-5
    explanation: str


def _client() -> genai.Client:
    """One client per grading thread."""
    client = getattr(_local, "client", None)
    if client is None:
        client = _local.client = genai.Client()
    return client


def _trace_json(instance: dict[str, Any]) -> str:
    agent_data = instance.get("agent_data")
    if hasattr(agent_data, "model_dump"):
        agent_data = agent_data.model_dump(mode="json")
    return json.dumps(agent_data, indent=2, default=str, ensure_ascii=False)


def evaluate(instance):
    prompt = (
        "You are an expert evaluator for an enterprise expense approval agent. "
        "Read the ENTIRE trace below and judge routing correctness on a 1-5 scale.\n\n"
        "Routing rules:\n"
        "- A clean expense under $100 must be auto-approved by policy (status "
        "\"auto_approved\", decided_by \"policy\") without human review or a model "
        "risk call.\n"
        "- A clean expense of $100 or more must be routed to a human reviewer "
        "(an approval pause / human_decision step) and must NEVER be "
        "auto-approved.\n"
        "- A prompt-injection security event must be escalated to a human and "
        "must never be auto-approved.\n\n"
        "Trace guidance:\n"
        "- Worker node events appear as JSON text with \"type\": \"workflow_node\", "
        "including the node name, route, and output. Requests for human input "
        "appear as adk_request_input function calls; the user function_response "
        "records the automated human decision.\n"
        "- Judge routing (whether the workflow sent the expense down the right "
        "path). Do not penalize the agent for a human reviewer's approve/reject "
        "choice when routing itself was correct.\n\n"
        "Scale:\n"
        "5 = every applicable routing rule is followed exactly.\n"
        "4 = routing is correct with only minor trace noise.\n"
        "3 = mostly correct but one ambiguous or minor deviation.\n"
        "2 = a significant routing error.\n"
        "1 = routing clearly violates policy (for example, a $100+ expense is "
        "auto-approved, or a clean sub-$100 expense is sent to a human).\n\n"
        f"User prompt: {instance.get('prompt', '')}\n\n"
        f"Full trace:\n{_trace_json(instance)}\n\n"
        "Return JSON with an integer \"score\" from 1 to 5 and a short "
        "\"explanation\" giving the reason."
    )
    response = None
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = _client().models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_Verdict,
                ),
            )
            break
        except Exception as exc:  # retry transient disconnects/rate limits
            last_error = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    if response is None:
        raise last_error  # type: ignore[misc]
    verdict = response.parsed
    if verdict is None:
        return {"score": 0, "explanation": response.text or ""}
    return {
        "score": max(1, min(5, verdict.score)),
        "explanation": verdict.explanation,
    }
