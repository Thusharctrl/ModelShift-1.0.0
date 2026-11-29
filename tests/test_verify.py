from __future__ import annotations

from pathlib import Path
from runpy import run_path


_verify = run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "verify.py"))


def test_unverified_record_without_timestamp_is_not_counted_as_verified():
    record = {
        "source_status": "unverified",
        "source_url": "https://example.com/lifecycle",
    }

    assert not _verify["_has_verified_evidence"](record)


def test_verified_record_requires_valid_https_url_and_timestamp():
    is_verified = _verify["_has_verified_evidence"]
    record = {
        "source_status": "ok",
        "source_url": "https://example.com/lifecycle",
        "verified_at": "2026-11-29T00:00:00Z",
    }

    assert is_verified(record)
    assert not is_verified({**record, "source_url": "http://example.com/lifecycle"})
    assert not is_verified({**record, "source_url": "https://example.com:bad/lifecycle"})
    assert not is_verified({**record, "verified_at": None})
    assert not is_verified({**record, "verified_at": "2026-11-29T00:00:00"})
