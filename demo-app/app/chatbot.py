"""Deterministic customer-conversation stub."""

import os

DEFAULT_MODEL = "gpt-4o"
ACTIVE_MODEL = os.getenv("SUPPORT_CHAT_MODEL", DEFAULT_MODEL)


class CustomerSupportBot:
    """Return a local placeholder response without calling a model provider."""

    def reply(self, message: str) -> str:
        if not message.strip():
            raise ValueError("message must not be empty")
        return f"[{ACTIVE_MODEL}] We received your message: {message.strip()}"
