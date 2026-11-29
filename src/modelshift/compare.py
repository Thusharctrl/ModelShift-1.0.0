"""Baseline comparison and concise diffs."""

from __future__ import annotations

import difflib
import json
import re
from typing import Any

from .models import BaselineDiff, ValidatorResult
from .validators import _preview, extract_json

_MAX_DIFF_LINES = 40


def _json_changes(baseline: Any, candidate: Any, path: str = "", limit: int = 12) -> list[str]:
    changes: list[str] = []
    if len(changes) >= limit:
        return changes
    if type(baseline) is not type(candidate) and not (
        isinstance(baseline, (int, float)) and isinstance(candidate, (int, float))
    ):
        changes.append(f"{path or '(root)'}: type {type(baseline).__name__} -> {type(candidate).__name__}")
        return changes
    if isinstance(baseline, dict):
        for key in sorted(set(baseline) | set(candidate)):
            if len(changes) >= limit:
                break
            if key not in candidate:
                changes.append(f"{path}{key}: removed")
            elif key not in baseline:
                changes.append(f"{path}{key}: added")
            else:
                changes.extend(_json_changes(baseline[key], candidate[key], f"{path}{key}.", limit - len(changes)))
        return changes
    if isinstance(baseline, list):
        if len(baseline) != len(candidate):
            changes.append(f"{path or '(root)'}: list length {len(baseline)} -> {len(candidate)}")
        for index in range(min(len(baseline), len(candidate))):
            if len(changes) >= limit:
                break
            changes.extend(
                _json_changes(baseline[index], candidate[index], f"{path}{index}.", limit - len(changes))
            )
        return changes
    if baseline != candidate:
        changes.append(
            f"{path or '(root)'}: {_preview(baseline, 80)!r} -> {_preview(candidate, 80)!r}"
        )
    return changes


def _normalized_lines(text: str) -> list[str]:
    return [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]


def compare_outputs(baseline_text: str, candidate_text: str) -> BaselineDiff:
    """Structural comparison when both sides are JSON, otherwise a unified text diff."""
    baseline_json, baseline_error = extract_json(baseline_text)
    candidate_json, candidate_error = extract_json(candidate_text)
    baseline_lines = _normalized_lines(baseline_text)
    candidate_lines = _normalized_lines(candidate_text)
    raw_diff = list(
        difflib.unified_diff(
            baseline_lines,
            candidate_lines,
            fromfile="baseline",
            tofile="candidate",
            lineterm="",
            n=2,
        )
    )
    changed = sum(1 for line in raw_diff if line.startswith(("+", "-")) and not line.startswith(("+++", "---")))
    diff_text = "\n".join(raw_diff[: _MAX_DIFF_LINES + 4]) or None
    if diff_text and len(raw_diff) > _MAX_DIFF_LINES + 4:
        diff_text += "\n... diff truncated"

    if baseline_error is None and candidate_error is None:
        changes = _json_changes(baseline_json, candidate_json)
        if not changes:
            return BaselineDiff(
                kind="json",
                changed_lines=0,
                summary="candidate output is structurally identical to the baseline",
                diff=None,
            )
        summary = f"{len(changes)} structural change(s): " + "; ".join(changes[:4])
        return BaselineDiff(kind="json", changed_lines=changed, summary=summary, diff=diff_text)

    identical = baseline_lines == candidate_lines
    summary = (
        "candidate output is identical to the baseline text"
        if identical
        else f"text differs in {changed} line(s)"
    )
    return BaselineDiff(kind="text", changed_lines=changed, summary=summary, diff=diff_text)


def baseline_equal(baseline_text: str, candidate_text: str) -> bool:
    baseline_json, baseline_error = extract_json(baseline_text)
    candidate_json, candidate_error = extract_json(candidate_text)
    if baseline_error is None and candidate_error is None:
        return baseline_json == candidate_json
    normalize = lambda text: re.sub(r"[ \t]+$", "", text.replace("\r\n", "\n"), flags=re.MULTILINE).strip()
    return normalize(baseline_text) == normalize(candidate_text)


def baseline_result(baseline_text: str, candidate_text: str) -> ValidatorResult:
    passed = baseline_equal(baseline_text, candidate_text)
    return ValidatorResult(
        validator="baseline_match",
        type="baseline_match",
        status="passed" if passed else "failed",
        message=(
            "candidate output matches the saved baseline"
            if passed
            else "candidate output differs from the saved baseline"
        ),
        actual=None if passed else _preview(candidate_text),
    )


__all__ = ["baseline_equal", "baseline_result", "compare_outputs"]
