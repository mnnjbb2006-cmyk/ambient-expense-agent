"""Decode incoming Pub/Sub-style expense events and human approval replies."""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any, Literal

from .models import Expense

ApprovalDecision = Literal["approved", "rejected"]

_APPROVE_WORDS = frozenset(
    {
        "approve",
        "approved",
        "yes",
        "y",
        "accept",
        "accepted",
        "ok",
        "okay",
        "confirm",
        "confirmed",
        "allow",
        "allowed",
    }
)
_REJECT_WORDS = frozenset(
    {
        "reject",
        "rejected",
        "no",
        "n",
        "deny",
        "denied",
        "decline",
        "declined",
        "refuse",
        "refused",
        "disapprove",
        "disapproved",
    }
)


def parse_expense_event(raw: str | bytes | dict[str, Any]) -> Expense:
    """Parse an expense from a JSON event whose details live under ``data``.

    ``data`` may be a plain JSON object (local testing), a JSON string, or
    base64-encoded JSON (a real Pub/Sub push envelope).
    """
    event = _load_event(raw)
    if not isinstance(event, dict):
        raise ValueError("Expense event must be a JSON object.")
    if "data" not in event:
        raise ValueError("Expense event must contain a 'data' key.")
    payload = _decode_data(event["data"])
    return Expense.model_validate(
        {
            key: payload[key]
            for key in ("amount", "submitter", "category", "description", "date")
            if key in payload
        }
    )


def _load_event(raw: str | bytes | dict[str, Any]) -> Any:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    if not isinstance(raw, str):
        raise ValueError(f"Unsupported event input type: {type(raw).__name__}.")
    text = raw.strip()
    if not text:
        raise ValueError("Expense event is empty.")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Expense event is not valid JSON: {exc.msg}.") from exc


def _decode_data(data: Any) -> dict[str, Any]:
    if isinstance(data, dict):
        return data
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    if not isinstance(data, str):
        raise ValueError(
            "Event 'data' must be a JSON object, a JSON string, or base64 JSON."
        )
    text = "".join(data.split())
    if not text:
        raise ValueError("Event 'data' is empty.")

    # Local testing: {"data": {"amount": ...}} already handled above, or
    # {"data": "{\"amount\": ...}"} arrives as a JSON string.
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        return parsed

    # Pub/Sub push: {"data": "<base64-encoded JSON object>"}.
    padded = text + "=" * (-len(text) % 4)
    try:
        decoded = base64.b64decode(padded, validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(
            "Event 'data' is neither a JSON object nor valid base64-encoded JSON."
        ) from exc
    try:
        parsed = json.loads(decoded)
    except json.JSONDecodeError as exc:
        raise ValueError("Base64-decoded event 'data' is not valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Decoded event 'data' must be a JSON object.")
    return parsed


def parse_approval_response(response: Any) -> tuple[ApprovalDecision, str]:
    """Parse a human approve/reject reply from ``ctx.resume_inputs``.

    Accepts plain text ("approve", "yes", "reject", "no"), booleans, or dicts
    such as ``{"decision": "approve"}`` / ``{"approved": true, "note": "..."}``.
    Unrecognized or ambiguous replies fail closed to rejected.
    """
    value = response
    for _ in range(5):
        if isinstance(value, dict):
            if "decision" in value:
                decision = _decision_from_value(value["decision"])
                if decision is not None:
                    return decision, _extract_note(value)
            if "approved" in value:
                decision = _decision_from_value(value["approved"])
                if decision is not None:
                    return decision, _extract_note(value)
            if "confirmed" in value:
                decision = _decision_from_value(value["confirmed"])
                if decision is not None:
                    return decision, _extract_note(value)
            for key in ("result", "response", "value", "input", "text"):
                if key in value:
                    value = value[key]
                    break
            else:
                break
        elif isinstance(value, bool):
            return ("approved" if value else "rejected"), ""
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                break
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, (dict, bool, str)) and parsed != value:
                value = parsed
                continue
            return _decision_from_text(text)
        else:
            break
    return (
        "rejected",
        f"Unrecognized approval reply {response!r}; rejected (fail-closed).",
    )


def _decision_from_value(value: Any) -> ApprovalDecision | None:
    if isinstance(value, bool):
        return "approved" if value else "rejected"
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, bool):
            return "approved" if parsed else "rejected"
        normalized = re.sub(r"[^a-z]+", " ", text.lower()).strip()
        words = normalized.split()
        if not words:
            return None
        if words[0] in _APPROVE_WORDS:
            return "approved"
        if words[0] in _REJECT_WORDS:
            return "rejected"
    return None


def _decision_from_text(text: str) -> tuple[ApprovalDecision, str]:
    normalized = re.sub(r"[^a-z]+", " ", text.lower()).strip()
    words = normalized.split()
    if not words:
        return "rejected", "Empty approval reply; rejected (fail-closed)."
    note = "" if len(words) == 1 else text
    if words[0] in _APPROVE_WORDS:
        return "approved", note
    if words[0] in _REJECT_WORDS:
        return "rejected", note
    return (
        "rejected",
        f"Unrecognized approval reply {text!r}; rejected (fail-closed).",
    )


def _extract_note(payload: dict[str, Any]) -> str:
    for key in ("note", "comment", "reason", "message"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""
