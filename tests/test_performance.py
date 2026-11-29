"""Measured scan performance against the NFR-07 target (1000 files / 15 s)."""

from __future__ import annotations

import time

from modelshift.scanner import scan_repository
from modelshift.settings import Settings

FILE_COUNT = 1000
TARGET_SECONDS = 15.0


def test_thousand_file_scan_meets_target(tmp_path):
    project = tmp_path / "large-project"
    project.mkdir()
    body = (
        '"""Generated module."""\n'
        "from openai import OpenAI\n\n"
        "client = OpenAI()\n"
        'MODEL = "gpt-4o-mini"\n\n\n'
        "def run(prompt: str) -> str:\n"
        "    return client.chat.completions.create(model=MODEL, messages=[]).choices[0]\n"
    )
    for index in range(FILE_COUNT):
        (project / f"module_{index:04d}.py").write_text(body, encoding="utf-8")

    started = time.perf_counter()
    scan = scan_repository(project, Settings())
    elapsed = time.perf_counter() - started

    print(f"scanned {scan.stats.files_scanned} files in {elapsed:.2f}s")
    assert scan.stats.files_scanned == FILE_COUNT
    assert scan.stats.findings >= FILE_COUNT
    assert elapsed < TARGET_SECONDS, f"scan of {FILE_COUNT} files took {elapsed:.1f}s"
