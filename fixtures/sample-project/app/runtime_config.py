"""Fixture: configuration assembled at runtime."""

from openai import OpenAI

client = OpenAI()
settings = {}
settings["model"] = "gpt-4o-mini"


def run(prompt: str) -> str:
    response = client.chat.completions.create(
        model=settings["model"],
        messages=[{"role": "user", "content": prompt}],
    )
    return response.choices[0].message.content
