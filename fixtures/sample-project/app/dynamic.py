"""Fixture: model IDs resolved from the environment at runtime."""

import os

from openai import OpenAI

client = OpenAI()

MODEL_FROM_ENV = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")


def complete(prompt: str) -> str:
    response = client.chat.completions.create(
        model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        messages=[{"role": "user", "content": prompt}],
    )
    return response.choices[0].message.content
