"""Deterministic ticket-summary stub."""

MODEL_ID = "gemini-2.5-pro"


def summarize_ticket(ticket_text: str) -> str:
    """Return the first sentence as a stand-in for a generated summary."""
    text = ticket_text.strip()
    if not text:
        raise ValueError("ticket_text must not be empty")
    return text.split(".", maxsplit=1)[0].strip() + "."
