"""Typed data contracts passed between workflow nodes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

RedactionCategory = Literal["ssn", "credit_card"]


class Expense(BaseModel):
    """An expense report extracted from an incoming event."""

    amount: float = Field(gt=0, description="Expense amount in USD.")
    submitter: str = Field(min_length=1, description="Who submitted the expense.")
    category: str = Field(min_length=1, description="Expense category.")
    description: str = Field(min_length=1, description="What the expense was for.")
    date: str = Field(min_length=1, description="Expense date (ISO format preferred).")
    redacted_categories: list[RedactionCategory] = Field(
        default_factory=list,
        description="Personal-data categories removed from the description.",
    )
    security_event: bool = Field(
        default=False,
        description="Whether prompt injection was detected in the description.",
    )
    security_signals: list[str] = Field(
        default_factory=list,
        description="Names of prompt-injection signals that triggered review.",
    )


class RiskReview(BaseModel):
    """Structured risk judgment returned by the model."""

    risk_level: Literal["low", "medium", "high"]
    risk_factors: list[str]
    summary: str


class ReviewedExpense(BaseModel):
    expense: Expense
    risk: RiskReview


class AlertedExpense(BaseModel):
    expense: Expense
    risk: RiskReview
    alert: str


class ExpenseOutcome(BaseModel):
    """The recorded result of the approval workflow."""

    status: Literal["auto_approved", "approved", "rejected"]
    decided_by: Literal["policy", "human"]
    reason: str
    expense: Expense | None = None
    risk: RiskReview | None = None
    alert: str | None = None
    redacted_categories: list[RedactionCategory] = Field(default_factory=list)
    security_event: bool = False
    security_signals: list[str] = Field(default_factory=list)
