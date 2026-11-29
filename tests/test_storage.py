"""SQLite state store behaviour."""

from __future__ import annotations

from modelshift.storage import StateStore


def test_state_store_round_trip(tmp_path):
    with StateStore(tmp_path / "state") as store:
        store.save_scan({"scan_id": "scan-1", "scan": {"stats": {"findings": 1}}})
        store.save_scan({"scan_id": "scan-2", "scan": {"stats": {"findings": 2}}})
        assert store.get_scan("scan-1").body["scan"]["stats"]["findings"] == 1
        assert store.latest_scan().id == "scan-2"

        store.save_run({"run_id": "run-1", "run": {"status": "passed"}})
        assert store.latest_run().body["run"]["status"] == "passed"

        store.save_artifact({"artifact_id": "artifact-1", "html_path": "x.html"})
        artifacts = store.list_records("artifact")
        assert artifacts[0].id == "artifact-1"

        store.save_registry_snapshot({"registry_id": "registry-1", "records": []})
        snapshot = store.latest_registry()
        assert snapshot.body["registry_id"] == "registry-1"

        written = store.write_registry({"registry_id": "registry-1", "records": []})
        assert written.is_file()
        assert written.name == "registry.json"

    # A new process (new StateStore) must see the same records.
    with StateStore(tmp_path / "state") as reopened:
        assert reopened.get_scan("scan-1") is not None
        assert reopened.get_run("run-1") is not None
        assert reopened.get_scan("missing") is None


def test_missing_records_return_none(tmp_path):
    with StateStore(tmp_path) as store:
        assert store.latest_scan() is None
        assert store.latest_run() is None
        assert store.latest_registry() is None
        assert store.list_records("artifact") == []
