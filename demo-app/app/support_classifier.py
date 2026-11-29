"""Deterministic support-ticket classification stub."""

MODEL_ID = "claude-sonnet-4-20250514"


def classify_ticket(ticket_text: str) -> dict[str, str]:
    """Classify a few illustrative keywords without making an inference call."""
    text = ticket_text.strip().lower()
    if not text:
        raise ValueError("ticket_text must not be empty")

    if any(word in text for word in ("charge", "invoice", "refund", "payment")):
        category = "billing"
    elif any(word in text for word in ("error", "crash", "login", "dashboard")):
        category = "technical"
    else:
        category = "general"

    return {"category": category, "priority": "normal"}
