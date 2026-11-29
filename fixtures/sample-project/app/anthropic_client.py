"""Fixture: Anthropic SDK with a module constant and an inline model ID."""

import anthropic

CLAUDE_MODEL = "claude-3-sonnet-20240229"


def ask(question: str) -> str:
    client = anthropic.Anthropic()
    message = client.messages.create(
        model="claude-2.1",
        max_tokens=256,
        messages=[{"role": "user", "content": question}],
    )
    return message.content[0].text


def summarise(text: str) -> str:
    client = anthropic.Anthropic()
    reply = client.messages.create(model=CLAUDE_MODEL, messages=[{"role": "user", "content": text}])
    return reply.content[0].text
