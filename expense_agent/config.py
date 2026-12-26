"""Configuration for the ambient expense approval agent."""

# Expenses below this amount are auto-approved without calling a model.
# Expenses at or above it go through LLM risk review and human approval.
AUTO_APPROVE_THRESHOLD_USD = 100.0

# Gemini model used only for the risk-judgment step.
MODEL = "gemini-3.5-flash-lite"
