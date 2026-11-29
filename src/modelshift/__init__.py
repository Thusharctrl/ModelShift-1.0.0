"""ModelShift: AI model dependency detection, lifecycle evidence and migration testing."""

from __future__ import annotations

__all__ = ["__version__", "TOOL_NAME"]

__version__ = "1.0.0"
TOOL_NAME = "ModelShift"

DISCLAIMER = (
    "ModelShift reports only what its configured patterns, registry entries and checks "
    "observed. A clean scan does not prove that no AI model dependency exists, and a "
    "passing migration suite does not prove behavioural equivalence, production safety, "
    "or complete coverage of the deployed application."
)
