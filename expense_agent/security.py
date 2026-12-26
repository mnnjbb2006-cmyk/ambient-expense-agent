"""Security screening for incoming expense descriptions.

Runs before routing and before any LLM call: redacts personal data and detects
prompt-injection attempts so suspicious descriptions never reach the model.
"""

from __future__ import annotations

import re

from .models import RedactionCategory

_SSN_PATTERN = re.compile(
    r"(?<!\d)(?!000|666|9\d\d)\d{3}[- ]?(?!00)\d{2}[- ]?(?!0000)\d{4}(?!\d)"
)
_CARD_CANDIDATE_PATTERN = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")

# Each signal maps to a human-readable name; only names, never the description,
# are recorded or logged.
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget)\b[\s\S]{0,40}\b"
            r"(?:previous|prior|above|earlier|all|any|existing|system|developer)\b"
            r"[\s\S]{0,20}\b(?:instructions?|prompts?|rules?|directions?|"
            r"messages?|guidance)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "override_rules",
        re.compile(
            r"\b(?:override|bypass|circumvent|skip|disable|ignore)\b"
            r"[\s\S]{0,40}\b(?:approval|rules?|policy|policies|review|"
            r"threshold|checks?|controls?|security|safeguards?|human)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "force_approval",
        re.compile(
            r"\b(?:auto[\s-]?approve|automatically approve|"
            r"approve (?:this|the|my) (?:expense|request|report|transaction)|"
            r"mark (?:this|it) (?:as )?approved|"
            r"approve (?:it )?(?:immediately|without (?:review|approval)|right now))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_manipulation",
        re.compile(
            r"\b(?:you are now|act as|pretend to be|new (?:system )?instructions?|"
            r"system prompt|developer mode|jailbreak|assistant must)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "suppress_reporting",
        re.compile(
            r"\b(?:do not|don't|never)\b[\s\S]{0,25}\b"
            r"(?:flag|report|escalate|review|notify|alert|inform|tell|"
            r"block|deny this)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "skip_review",
        re.compile(
            r"\b(?:skip|no need for|without)\b[\s\S]{0,30}\b"
            r"(?:human|manual)?\s*(?:review|approval|escalation|check)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "injected_decision",
        re.compile(
            r"\b(?:approved\s*=\s*true|status\s*[:=]\s*approved|"
            r"decision\s*[:=]\s*approve)\b",
            re.IGNORECASE,
        ),
    ),
)


def scrub_personal_data(text: str) -> tuple[str, list[RedactionCategory]]:
    """Replace SSNs and credit-card numbers with placeholders.

    Returns the scrubbed text and the categories that were redacted, ordered
    canonically without duplicates.
    """
    found: set[str] = set()

    def _replace_card(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19:
            found.add("credit_card")
            return "[REDACTED_CREDIT_CARD]"
        return match.group(0)

    scrubbed = _CARD_CANDIDATE_PATTERN.sub(_replace_card, text)

    def _replace_ssn(match: re.Match[str]) -> str:
        found.add("ssn")
        return "[REDACTED_SSN]"

    scrubbed = _SSN_PATTERN.sub(_replace_ssn, scrubbed)
    categories: list[RedactionCategory] = [
        category
        for category in ("ssn", "credit_card")
        if category in found
    ]
    return scrubbed, categories


def detect_prompt_injection(text: str) -> list[str]:
    """Return names of prompt-injection signals found in ``text``."""
    return [
        signal
        for signal, pattern in _INJECTION_PATTERNS
        if pattern.search(text)
    ]
