"""SQLite-backed local state: scans, runs, artifacts and registry snapshots.

The PRD allows a local JSON/SQLite cache and requires offline report regeneration, so
each stored record keeps the complete JSON payload the report renderer needs.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .models import iso

RecordKind = Literal["scan", "run", "artifact", "registry"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    kind       TEXT NOT NULL,
    id         TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body       TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);
CREATE INDEX IF NOT EXISTS idx_records_kind_created ON records (kind, created_at DESC);
"""


@dataclass
class StoredRecord:
    kind: str
    id: str
    created_at: str
    body: dict[str, Any]


class StateStore:
    """Small, dependency-free persistence layer under ``<state-dir>/modelshift.sqlite3``."""

    def __init__(self, state_dir: Path | str) -> None:
        self.state_dir = Path(state_dir).expanduser()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.state_dir / "modelshift.sqlite3"
        self._connection = sqlite3.connect(self.db_path)
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    # -- lifecycle ---------------------------------------------------------------
    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "StateStore":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- writes ------------------------------------------------------------------
    def save(self, kind: RecordKind, record_id: str, body: dict[str, Any]) -> None:
        payload = json.dumps(body, sort_keys=True, ensure_ascii=False)
        self._connection.execute(
            "INSERT OR REPLACE INTO records (kind, id, created_at, body) VALUES (?, ?, ?, ?)",
            (kind, record_id, iso(datetime.now(timezone.utc)), payload),
        )
        self._connection.commit()

    def save_scan(self, scan_payload: dict[str, Any]) -> str:
        scan_id = scan_payload["scan_id"]
        self.save("scan", scan_id, scan_payload)
        return scan_id

    def save_run(self, run_payload: dict[str, Any]) -> str:
        run_id = run_payload["run_id"]
        self.save("run", run_id, run_payload)
        return run_id

    def save_artifact(self, payload: dict[str, Any]) -> str:
        artifact_id = payload["artifact_id"]
        self.save("artifact", artifact_id, payload)
        return artifact_id

    def save_registry_snapshot(self, registry_payload: dict[str, Any]) -> str:
        registry_id = str(registry_payload.get("registry_id") or "modelshift-registry")
        snapshot_id = f"{registry_id}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        self.save("registry", snapshot_id, registry_payload)
        return snapshot_id

    # -- reads -------------------------------------------------------------------
    def _row(self, kind: str, record_id: str) -> StoredRecord | None:
        row = self._connection.execute(
            "SELECT kind, id, created_at, body FROM records WHERE kind = ? AND id = ?",
            (kind, record_id),
        ).fetchone()
        return self._row_to_record(row) if row else None

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> StoredRecord:
        return StoredRecord(
            kind=row["kind"],
            id=row["id"],
            created_at=row["created_at"],
            body=json.loads(row["body"]),
        )

    def get_scan(self, scan_id: str) -> StoredRecord | None:
        return self._row("scan", scan_id)

    def get_run(self, run_id: str) -> StoredRecord | None:
        return self._row("run", run_id)

    def latest(self, kind: RecordKind) -> StoredRecord | None:
        row = self._connection.execute(
            "SELECT kind, id, created_at, body FROM records WHERE kind = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (kind,),
        ).fetchone()
        return self._row_to_record(row) if row else None

    def latest_scan(self) -> StoredRecord | None:
        return self.latest("scan")

    def latest_run(self) -> StoredRecord | None:
        return self.latest("run")

    def latest_registry(self) -> StoredRecord | None:
        return self.latest("registry")

    def list_records(self, kind: RecordKind, limit: int = 20) -> list[StoredRecord]:
        rows = self._connection.execute(
            "SELECT kind, id, created_at, body FROM records WHERE kind = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (kind, limit),
        ).fetchall()
        return [self._row_to_record(row) for row in rows]

    # -- registry handoff --------------------------------------------------------
    @property
    def registry_path(self) -> Path:
        return self.state_dir / "registry.json"

    def write_registry(self, registry_payload: dict[str, Any]) -> Path:
        self.registry_path.write_text(
            json.dumps(registry_payload, indent=2) + "\n", encoding="utf-8"
        )
        return self.registry_path
