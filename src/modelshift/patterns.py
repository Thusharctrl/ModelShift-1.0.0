"""The supported detection matrix.

Everything the scanner may report is enumerated here. The PRD's audit asked for a
testable, fixture-backed matrix instead of "known provider patterns", so this module is
the single source of truth and ``docs/SUPPORTED_PATTERNS.md`` mirrors it.
"""

from __future__ import annotations

import re

from .models import Provider

#: Argument / configuration keys that carry a model identifier.
MODEL_KEYS: frozenset[str] = frozenset(
    {
        "model",
        "model_name",
        "model_id",
        "llm_model",
        "default_model",
        "model_deployment",
        "deployment_name",
        "deployment",
        "engine",
    }
)

#: Keys whose value may be a deployment label rather than a canonical model ID. These
#: are reported only when the value looks like a model ID, names a known model family,
#: or the call site is an Azure/OpenAI client (``engine`` alone is far too generic).
DEPLOYMENT_KEYS: frozenset[str] = frozenset(
    {"deployment", "deployment_name", "deployment_id", "engine", "model_deployment"}
)

#: Substrings that mark a key name as model-related even in env/config files.
MODEL_KEY_HINT = re.compile(r"(?i)(?:^|_)(?:llm_?)?(?:model|deployment|engine)(?:$|_)")
MODEL_FAMILY_HINT = re.compile(r"(?i)(?:gpt|claude|gemini|gemma|bison|davinci|o1|o3|o4)")

PROVIDER_PATTERNS: tuple[tuple[Provider, re.Pattern[str]], ...] = (
    (
        Provider.openai,
        re.compile(
            r"^(?:"
            r"gpt-[0-9][A-Za-z0-9._\-:]*"
            r"|gpt-[A-Za-z][A-Za-z0-9._\-:]*"
            r"|o[1-9](?:-[A-Za-z0-9._\-]+)?"
            r"|chatgpt-[A-Za-z0-9._\-]+"
            r"|text-(?:davinci|curie|babbage|ada)-\d{3}"
            r"|davinci-\d{3}"
            r"|text-embedding-[A-Za-z0-9._\-]+"
            r"|text-moderation-[A-Za-z0-9._\-]+"
            r"|omni-moderation-[A-Za-z0-9._\-]+"
            r"|dall-e-\d+"
            r"|whisper-\d+"
            r"|tts-\d+"
            r")$",
            re.IGNORECASE,
        ),
    ),
    (Provider.anthropic, re.compile(r"^claude-[A-Za-z0-9._\-]+$", re.IGNORECASE)),
    (
        Provider.google,
        re.compile(
            r"^(?:models/)?(?:"
            r"gemini-[A-Za-z0-9._\-]+"
            r"|gemma-[A-Za-z0-9._\-]+"
            r"|text-bison(?:-\d+)?"
            r"|chat-bison(?:-\d+)?"
            r"|code-bison(?:-\d+)?"
            r"|text-unicorn(?:-\d+)?"
            r")$",
            re.IGNORECASE,
        ),
    ),
)

#: Root module / client names that identify a provider SDK call.
SDK_ROOTS: tuple[tuple[tuple[str, ...], Provider], ...] = (
    (("anthropic", "claude"), Provider.anthropic),
    (("google", "genai", "vertexai", "gemini"), Provider.google),
    (("azure",), Provider.azure_openai),
    (("openai",), Provider.openai),
)

#: Constructors that take the model ID as their first positional argument.
POSITIONAL_MODEL_CTORS: dict[str, Provider] = {
    "GenerativeModel": Provider.google,
    "ChatCompletion": Provider.openai,
}

_VALID_ID_CHARS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-:]{1,80}$")


def normalize_model_id(value: str) -> str:
    """Normalise a value for exact matching (lowercase, trimmed, no provider prefix)."""
    normalized = value.strip().strip("\"'").lower()
    if normalized.startswith("models/"):
        normalized = normalized[len("models/") :]
    return normalized


def looks_like_model_id(value: str | None) -> bool:
    if not value:
        return False
    candidate = value.strip()
    if not _VALID_ID_CHARS.match(candidate):
        return False
    return infer_provider(candidate) is not None


def infer_provider(value: str | None) -> Provider | None:
    """Infer the provider from a model-ID value, or ``None`` when it matches no pattern."""
    if not value:
        return None
    candidate = value.strip()
    for provider, pattern in PROVIDER_PATTERNS:
        if pattern.match(candidate):
            return provider
    return None


def provider_from_key(key: str) -> Provider | None:
    """Infer the provider from an option/config/env key name such as ``OPENAI_MODEL``."""
    lowered = key.lower()
    if "azure" in lowered and "openai" in lowered:
        return Provider.azure_openai
    for token, provider in (
        ("openai", Provider.openai),
        ("anthropic", Provider.anthropic),
        ("claude", Provider.anthropic),
        ("gemini", Provider.google),
        ("google", Provider.google),
        ("vertex", Provider.google),
        ("azure", Provider.azure_openai),
    ):
        if token in lowered:
            return provider
    return None


def provider_from_dotted_name(dotted: str | None) -> Provider | None:
    """Infer the provider from a call target such as ``openai.chat.completions.create``."""
    if not dotted:
        return None
    tokens = re.split(r"[.\[]", dotted.lower())
    for group, provider in SDK_ROOTS:
        for token in tokens:
            if token in group:
                return provider
    return None


def is_model_key(key: str | None) -> bool:
    return bool(key) and key.strip().lower() in MODEL_KEYS


def is_deployment_key(key: str | None) -> bool:
    return bool(key) and key.strip().lower() in DEPLOYMENT_KEYS
