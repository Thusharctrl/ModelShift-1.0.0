"""Regenerate fixtures/sample-project-expected.json from the current scanner.

The fixture JSON is the regression ground truth for the sample project. Review the diff
whenever this script changes the file: a change here means detection behaviour changed.
"""

from __future__ import annotations

import json
from pathlib import Path

from modelshift.scanner import scan_repository
from modelshift.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "fixtures" / "sample-project"
TARGET = ROOT / "fixtures" / "sample-project-expected.json"


def main() -> None:
    settings = Settings()
    scan = scan_repository(SAMPLE, settings)
    payload = {
        "description": (
            "Ground truth for fixtures/sample-project. Regenerate with "
            "python scripts/derive_expected_findings.py after an intentional detection change."
        ),
        "files_scanned": scan.stats.files_scanned,
        "skipped_reasons": dict(sorted(scan.skipped_reasons.items())),
        "negative_paths": ["app/negatives.py"],
        "never_scanned_paths": [
            ".env",
            "node_modules/vendor-sdk/index.py",
            ".venv/lib/python3.12/site-packages/vendor.py",
        ],
        "findings": [
            {
                "path": finding.path,
                "line": finding.line,
                "model_id": finding.model_id,
                "value": finding.value,
                "detection_type": finding.detection_type,
                "provider": finding.provider.value,
                "review_state": finding.review_state.value,
            }
            for finding in scan.findings
        ],
    }
    TARGET.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {TARGET} with {len(payload['findings'])} findings")


if __name__ == "__main__":
    main()
