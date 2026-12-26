# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""ADK 2.x graph workflow for approving incoming expense reports."""

from __future__ import annotations

import logging

from dotenv import load_dotenv
from google.adk.agents.context import Context
from google.adk.apps import App, ResumabilityConfig
from google.adk.events.event import Event
from google.adk.events.event_actions import EventActions
from google.adk.events.request_input import RequestInput
from google.adk.workflow import START, Workflow, node
from google.genai import types

from .config import AUTO_APPROVE_THRESHOLD_USD
from .models import (
    AlertedExpense,
    Expense,
    ExpenseOutcome,
    ReviewedExpense,
)
from .parsing import parse_approval_response, parse_expense_event
from .risk import generate_risk_review

load_dotenv()

logger = logging.getLogger(__name__)

APPROVAL_INTERRUPT_ID = "expense_approval"


@node(name="parse_expense")
def parse_expense(node_input: str):
    """Decode the incoming event and validate the expense fields."""
    try:
        expense = parse_expense_event(node_input)
    except Exception as exc:
        outcome = ExpenseOutcome(
            status="rejected",
            decided_by="policy",
            reason=f"Invalid expense event: {exc}",
        )
        return Event(
            output=outcome.model_dump(mode="json"),
            actions=EventActions(route="invalid"),
        )
    return Event(
        output=expense.model_dump(mode="json"),
        actions=EventActions(route="valid"),
    )


@node(name="route_by_amount")
def route_by_amount(node_input: Expense):
    """Keep the dollar threshold and routing in plain Python."""
    expense = node_input
    if expense.amount < AUTO_APPROVE_THRESHOLD_USD:
        route = "auto_approve"
    else:
        route = "needs_review"
    return Event(
        output=expense.model_dump(mode="json"),
        actions=EventActions(route=route),
    )


@node(name="auto_approve")
def auto_approve(node_input: Expense):
    """Approve an under-threshold expense without calling a model."""
    expense = node_input
    outcome = ExpenseOutcome(
        status="auto_approved",
        decided_by="policy",
        reason=(
            f"${expense.amount:.2f} is under the "
            f"${AUTO_APPROVE_THRESHOLD_USD:.2f} auto-approval threshold."
        ),
        expense=expense,
    )
    return Event(output=outcome.model_dump(mode="json"))


@node(name="assess_risk")
def assess_risk(node_input: Expense):
    """Ask the model for risk factors; this is the only LLM call."""
    expense = node_input
    risk = generate_risk_review(expense)
    reviewed = ReviewedExpense(expense=expense, risk=risk)
    return Event(output=reviewed.model_dump(mode="json"))


@node(name="raise_alert")
def raise_alert(node_input: ReviewedExpense):
    """Raise an alert for an over-threshold expense before approval."""
    reviewed = node_input
    risk = reviewed.risk
    factors = "; ".join(risk.risk_factors) or "none"
    alert = (
        f"Expense alert: {reviewed.expense.submitter} submitted "
        f"${reviewed.expense.amount:.2f} ({reviewed.expense.category}, "
        f"{reviewed.expense.date}); risk={risk.risk_level}; factors={factors}."
    )
    logger.warning(alert)
    alerted = AlertedExpense(expense=reviewed.expense, risk=risk, alert=alert)
    return Event(output=alerted.model_dump(mode="json"))


@node(name="human_decision", rerun_on_resume=True)
async def human_decision(ctx: Context, node_input: AlertedExpense):
    """Pause for a human approve/reject decision using RequestInput."""
    if APPROVAL_INTERRUPT_ID not in ctx.resume_inputs:
        expense = node_input.expense
        risk = node_input.risk
        factors = "\n".join(f"- {factor}" for factor in risk.risk_factors) or "- none"
        message = (
            f"ALERT: {node_input.alert}\n"
            f"Expense: ${expense.amount:.2f} for {expense.category} by "
            f"{expense.submitter} on {expense.date}\n"
            f"Description: {expense.description}\n"
            f"Risk level: {risk.risk_level}\n"
            f"Risk factors:\n{factors}\n"
            f"Summary: {risk.summary}\n\n"
            'Reply "approve" or "reject".'
        )
        yield RequestInput(interrupt_id=APPROVAL_INTERRUPT_ID, message=message)
        return

    decision, note = parse_approval_response(ctx.resume_inputs[APPROVAL_INTERRUPT_ID])
    status = "approved" if decision == "approved" else "rejected"
    reason = (
        "Human reviewer approved the expense after risk review."
        if decision == "approved"
        else "Human reviewer rejected the expense after risk review."
    )
    if note:
        reason = f"{reason} Note: {note}"
    outcome = ExpenseOutcome(
        status=status,
        decided_by="human",
        reason=reason,
        expense=node_input.expense,
        risk=node_input.risk,
        alert=node_input.alert,
    )
    yield Event(
        output=outcome.model_dump(mode="json"),
        actions=EventActions(route=decision),
    )


@node(name="record_outcome")
def record_outcome(ctx: Context, node_input: ExpenseOutcome):
    """Persist the outcome in session state and emit the user-facing result."""
    entry = node_input.model_dump(mode="json")
    history = [*ctx.state.get("expense_outcomes", []), entry]
    message = _format_outcome(node_input)
    logger.info("Recorded expense outcome: %s", entry)
    yield Event(
        content=types.Content(
            role="model",
            parts=[types.Part(text=message)],
        ),
        actions=EventActions(
            state_delta={
                "expense_outcomes": history,
                "last_expense_outcome": entry,
            }
        ),
    )
    yield Event(output=entry)


def _format_outcome(outcome: ExpenseOutcome) -> str:
    if outcome.expense is None:
        return f"Expense result: {outcome.status.replace('_', ' ')}. {outcome.reason}"
    expense = outcome.expense
    summary = (
        f"Expense {outcome.status.replace('_', ' ')}: "
        f"${expense.amount:.2f} - {expense.category} - {expense.submitter} "
        f"on {expense.date}. {outcome.reason}"
    )
    if outcome.risk is not None:
        summary += f" Risk level: {outcome.risk.risk_level}."
    if outcome.alert:
        summary += f" Alert: {outcome.alert}"
    return summary


root_agent = Workflow(
    # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml.
    name="ambient_expense_agent",
    description=(
        "Approves incoming expense events: auto-approves below the threshold, "
        "otherwise reviews risk with Gemini and pauses for human approval."
    ),
    edges=[
        (START, parse_expense),
        (parse_expense, {"valid": route_by_amount, "invalid": record_outcome}),
        (
            route_by_amount,
            {"auto_approve": auto_approve, "needs_review": assess_risk},
        ),
        (auto_approve, record_outcome),
        (assess_risk, raise_alert),
        (raise_alert, human_decision),
        (
            human_decision,
            {"approved": record_outcome, "rejected": record_outcome},
        ),
    ],
)

app = App(
    root_agent=root_agent,
    name="expense_agent",
    resumability_config=ResumabilityConfig(is_resumable=True),
)
