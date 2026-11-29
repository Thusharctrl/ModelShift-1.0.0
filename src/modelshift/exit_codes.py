"""Documented process exit codes.

Only configuration problems and explicitly opted-in (`--ci`) critical findings produce a
non-zero code; a warning-level scan is still a successful command.
"""

from __future__ import annotations

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_USAGE = 2
EXIT_LIFECYCLE = 3
EXIT_REGRESSION = 4

EXIT_CODE_DOC = {
    EXIT_OK: "success: nothing failed that the active policy treats as critical",
    EXIT_INTERNAL: "internal error or unhandled failure",
    EXIT_USAGE: "usage, configuration, manifest or registry error",
    EXIT_LIFECYCLE: "critical lifecycle finding under --ci (retired, or retirement inside the critical window)",
    EXIT_REGRESSION: "migration regression under --ci (failed case or exceeded failure threshold)",
}
