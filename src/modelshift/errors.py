"""Typed errors mapped to documented CLI exit codes (see docs/CLI.md)."""

from __future__ import annotations

from .exit_codes import EXIT_INTERNAL, EXIT_USAGE


class ModelShiftError(Exception):
    """Base class for expected, user-facing failures."""

    exit_code = EXIT_INTERNAL


class UsageError(ModelShiftError):
    """Bad arguments or unusable paths."""

    exit_code = EXIT_USAGE


class ConfigError(UsageError):
    """Invalid configuration file."""


class ManifestError(UsageError):
    """Invalid migration suite manifest, baseline or validator definition."""


class RegistryError(UsageError):
    """Invalid or unreadable lifecycle registry."""


class SourceFetchError(ModelShiftError):
    """An approved lifecycle source could not be retrieved or parsed.

    Callers preserve previously stored lifecycle facts and record the failed attempt.
    """


class ProviderError(ModelShiftError):
    """A live provider call failed after the configured retries."""

    def __init__(self, message: str, *, error_code: str = "provider_error") -> None:
        super().__init__(message)
        self.error_code = error_code
