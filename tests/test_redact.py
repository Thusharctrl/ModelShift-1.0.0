"""Secret redaction (NFR-02)."""

from __future__ import annotations

import pytest

from modelshift.redact import REDACTED, contains_likely_secret, redact, redact_obj


@pytest.mark.parametrize(
    "value",
    [
        "sk-proj-abcdef0123456789abcdef",
        "sk-ant-api03-abcdefghijklmnop",
        "AIzaSyA1234567890abcdefghijklmnopqrst",
        "ghp_abcdefghijklmnopqrstuvwxyz012345",
        "AKIAIOSFODNN7EXAMPLE",
        "xoxb-1234567890-abcdefghij",
        "Authorization: Bearer abcdefghijklmnopqrst",
        "api_key=abcdef1234567890",
        "password: hunter2hunter2",
    ],
)
def test_known_credential_shapes_are_redacted(value):
    cleaned = redact(value)
    assert REDACTED in cleaned
    assert contains_likely_secret(value)
    assert not contains_likely_secret(cleaned)


def test_ordinary_text_is_untouched():
    text = 'model="gpt-4o" # deprecated in 2026'
    assert redact(text) == text
    assert redact(None) is None


def test_nested_structures_are_redacted():
    payload = {
        "findings": [{"snippet": 'MODEL = "gpt-4"  # token=abcdef1234567890'}],
        "note": "sk-abcdef0123456789abcdef",
        "count": 3,
    }
    cleaned = redact_obj(payload)
    assert "abcdef1234567890" not in cleaned["findings"][0]["snippet"]
    assert cleaned["note"] == REDACTED
    assert cleaned["count"] == 3
