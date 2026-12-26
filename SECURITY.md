# Security Policy

## Reporting a vulnerability

Please do not open a public GitHub issue for security vulnerabilities.

Report suspected vulnerabilities privately using GitHub's **Security → Report a vulnerability** advisory flow for this repository. Include:

- A description of the issue and its potential impact
- Reproduction steps or a minimal proof of concept
- Any relevant logs or traces with secrets and personal data removed

Please avoid including real personal data, API keys, or credentials in reports.

## Scope

This project processes untrusted expense descriptions and makes approval-routing decisions. Areas of particular interest include:

- PII redaction bypasses (SSNs, credit-card numbers, or other sensitive data reaching the model, alerts, state, or responses)
- Prompt-injection detection bypasses
- Incorrect auto-approval of expenses at or above the review threshold
- Approval or rejection of expenses without the required human-in-the-loop step

## Secrets

API keys and cloud credentials belong in environment variables or a secret manager. `.env` is gitignored; do not commit secrets to the repository.
