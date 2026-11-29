"""Fixture: Google Gemini with a positional model argument."""

import google.generativeai as genai

genai.configure(api_key="fixture-key-not-real")

model = genai.GenerativeModel("gemini-1.0-pro")


def generate(prompt: str) -> str:
    response = model.generate_content(prompt)
    return response.text
