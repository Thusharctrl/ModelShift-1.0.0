"""Fixture: OpenAI SDK usage with a deprecated and a retired model."""

import os

import openai
from openai import OpenAI

client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY", "sk-fixture-not-a-real-key"))

SYSTEM_PROMPT = "You summarise support tickets."


def classify_ticket(text: str) -> str:
    response = client.chat.completions.create(
        model="gpt-4",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        temperature=0,
    )
    return response.choices[0].message.content


def legacy_summary(text: str) -> str:
    completion = openai.Completion.create(
        model="text-davinci-003",
        prompt=text,
        max_tokens=64,
    )
    return completion.choices[0].text
