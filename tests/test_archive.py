from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

from orca_ops.archive import ArchiveError, _current_windows_sid, _validate_windows_acl, _windows_acl_snapshot, archive_eligible, default_ledger_path, init_archive_schema, open_ledger, replay_current, replay_preflight
from orca_ops.cli import main
from orca_ops.storage import init_db, rows, upsert_observations

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def mocked_restricted_windows_acl(monkeypatch):
    import orca_ops.archive as archive_module

    current, system, admins = "S-1-5-21-1", "S-1-5-18", "S-1-5-32-544"
    monkeypatch.setattr(archive_module, "_windows_acl_snapshot", lambda _path: {
        "currentSid": current, "ownerSid": current, "protected": True,
        "access": [{"sid": sid, "inherited": False, "type": "Allow", "rights": 0x1F01FF}
                   for sid in (current, system, admins)]})
    monkeypatch.setattr(archive_module, "_validate_windows_acl", lambda _path, **_kwargs: None)
    monkeypatch.setattr(archive_module, "_restrict_windows_acl", lambda _path: None)


def test_default_ledger_path_uses_per_user_root_when_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_ledger_path() == tmp_path / "orca-ops" / "data" / "ledger.sqlite"


def _config(tmp_path: Path) -> Path:
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    for name in ("plans.toml", "metrics.toml", "acceptance.toml"):
        shutil.copyfile(ROOT / "config" / name, config / name)
    return config


def _seed(db_path: Path, *, unsafe: bool = False) -> None:
    db = init_db(db_path)
    upsert_observations(db, [{"id": "run1", "source_id": "run:run1", "automationId": "a1",
                              "observed_at": "2020-01-02T12:00:00Z", "status": "completed",
                              **({"private": "sentinel"} if unsafe else {})}])
    db.execute("INSERT INTO collection_attempts VALUES(?,?,?,?,?,?,?)",
                ("attempt1", "a1", "2020-01-02T12:00:00Z", 1, 0, 0, 1))
    db.commit()
    db.close()


def _replay_fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    upsert_observations(db, [{"id": "run1", "source_id": "run:run1", "automationId": "a1",
        "observed_at": "2020-01-02T12:00:00Z", "scheduledFor": "2020-01-02T12:00:00Z",
        "startedAt": "2020-01-02T12:00:01Z", "trigger": "scheduled", "status": "completed"}])
    db.close()
    config = tmp_path / "replay-config"
    config.mkdir()
    (config / "plans.toml").write_text('''version = "1.0"
[[plan]]
automation_id = "a1"
schedule_revision = 1
timezone = "UTC"
rrule = "FREQ=DAILY;BYHOUR=12"
grace_minutes = 0
acceptance_predicate_ref = "p1"
''', encoding="utf-8")
    (config / "metrics.toml").write_text('''[metrics.A01]
formula = "n / d"
version = "1.0"
window = "UTC day"
missing_rule = "unknown"
minimum_sample = 1
''', encoding="utf-8")
    (config / "acceptance.toml").write_text('''version = "1.0"
[[acceptance]]
id = "p1"
version = 1
applies_to = { automation_id = "a1" }
on_missing_field = "NOT_RUN"
checks = [{ id = "status", method = "field_eq", field = "status", value = "completed" }]
''', encoding="utf-8")
    archive = tmp_path / "archive"
    archive_eligible(db_path, config, archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    # Build a synthetic complete-input shard: the execution contract supports
    # complete projected metadata even when ordinary prose-heavy configs are partial.
    shard_path = archive / "2020-01-02.jsonl.gz"
    document = json.loads(gzip.decompress(shard_path.read_bytes()))
    document["missing_dependencies"] = []
    for record in document["records"]:
        if record["kind"] == "config":
            record["missing_dependencies"] = []
    raw = (json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
    compressed = gzip.compress(raw, mtime=0)
    shard_path.write_bytes(compressed)
    manifest_path = archive / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = manifest["shards"][0]
    entry["sha256"] = hashlib.sha256(raw).hexdigest()
    entry["compressed_sha256"] = hashlib.sha256(compressed).hexdigest()
    entry["missing_dependencies"] = []
    entry["input_completeness"] = "complete"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return db_path, config, archive


def _backup_fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "profile"
    data = root / "data"
    data.mkdir(parents=True)
    ledger = data / "ledger.sqlite"
    _seed(ledger)
    archive = data / "archive"
    archive_eligible(ledger, _config(tmp_path), archive,
                     as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    db = init_db(ledger)
    upsert_observations(db, [{"id": "recent", "source_id": "run:recent", "automationId": "a1",
                              "observed_at": datetime.now(timezone.utc).isoformat(), "status": "completed"}])
    db.close()
    return root, ledger, archive


def test_archive_writes_compressed_contract_and_removes_only_expired_rows(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    result = archive_eligible(db_path, _config(tmp_path), tmp_path / "archive",
                              as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert result["rows_archived"] == 2
    shard = tmp_path / "archive" / "2020-01-02.jsonl.gz"
    doc = json.loads(gzip.decompress(shard.read_bytes()))
    assert doc["contract_version"] == 1 and doc["metadata_only"] is True
    assert {item["table"] for item in doc["records"] if item["kind"] == "row"} == {"observations", "collection_attempts"}
    db = init_db(db_path)
    assert rows(db, "observations") == [] and rows(db, "collection_attempts") == []
    assert db.execute("SELECT count(*) FROM archive_markers").fetchone()[0] == 1
    db.close()
    checked = replay_preflight(tmp_path / "archive", start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                               executable_commit=doc["source_commit"])
    assert checked["status"] == "partial_missing_data" and checked["successful"] is False
    assert any(dep.startswith("config.metrics.A01.formula") for dep in checked["missing_dependencies"])


def test_archive_allowlist_failure_keeps_entire_hot_batch(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path, unsafe=True)
    with pytest.raises(ArchiveError, match="allowlist"):
        archive_eligible(db_path, _config(tmp_path), tmp_path / "archive",
                         as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    db = init_db(db_path)
    assert len(rows(db, "observations")) == 1 and len(rows(db, "collection_attempts")) == 1
    assert not list((tmp_path / "archive").glob("*.jsonl.gz"))
    db.close()


def test_free_text_is_excluded_and_dependent_replay_is_partial(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    upsert_observations(db, [{"id": "safe-run", "source_id": "run:safe-run", "automationId": "a1",
        "observed_at": "2020-01-02T12:00:00Z", "status": "completed", "trigger": "scheduled",
        "workspaceDisplayName": "WORKSPACE_SENTINEL", "title": "TITLE_SENTINEL", "sourceContext": {"path": "SOURCE_PATH_SENTINEL"},
        "outputSnapshot": {"truncated": False, "content": "OUTPUT_SENTINEL"},
        "error": {"message": "ERROR_SENTINEL", "name": "ERROR_NAME_SENTINEL"},
        "usage": {"provider": "PRIVATE_PROVIDER_SENTINEL", "model": "PRIVATE_MODEL_SENTINEL", "totalTokens": 9}}])
    db.close()
    archive = tmp_path / "archive"
    archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    shard = gzip.decompress((archive / "2020-01-02.jsonl.gz").read_bytes()).decode()
    for sentinel in ("WORKSPACE_SENTINEL", "TITLE_SENTINEL", "SOURCE_PATH_SENTINEL", "OUTPUT_SENTINEL",
                     "ERROR_SENTINEL", "ERROR_NAME_SENTINEL", "PRIVATE_PROVIDER_SENTINEL", "PRIVATE_MODEL_SENTINEL"):
        assert sentinel not in shard
    document = json.loads(shard)
    observation = next(record["value"] for record in document["records"] if record.get("table") == "observations")
    payload = json.loads(observation["payload_json"])
    assert payload["status"] == "completed" and payload["usage"]["totalTokens"] == 9
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                              current_version=True)
    assert result["status"] == "partial_missing_data" and result["successful"] is False
    assert any(dep.startswith("observations.workspaceDisplayName") for dep in result["missing_dependencies"])
    assert any(dep.startswith("observations.error") for dep in result["missing_dependencies"])
    config = _config(tmp_path)
    metrics = config / "metrics.toml"
    metrics.write_text(metrics.read_text(encoding="utf-8").replace("confirmed_fired_occurrences / N_expected", "METRIC_TEXT_SENTINEL"), encoding="utf-8")
    acceptance = config / "acceptance.toml"
    acceptance.write_text(acceptance.read_text(encoding="utf-8").replace('value = "completed"', 'value = "ACCEPTANCE_TEXT_SENTINEL"'), encoding="utf-8")
    reprobe = tmp_path / "reprobe-archive"
    reprobe_db = tmp_path / "reprobe.sqlite"
    _seed(reprobe_db)
    archive_eligible(reprobe_db, config, reprobe, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    config_shard = gzip.decompress((reprobe / "2020-01-02.jsonl.gz").read_bytes()).decode()
    assert "METRIC_TEXT_SENTINEL" not in config_shard and "ACCEPTANCE_TEXT_SENTINEL" not in config_shard
    assert "config.acceptance" in config_shard
    from orca_ops.cli import _project_report_model
    report = _project_report_model({"additional_runs": [{"automation_id": "a1", "status": "fired", "title": "REPORT_SENTINEL"}]})
    assert "REPORT_SENTINEL" not in json.dumps(report)


def test_report_projection_omits_unapproved_text_and_marks_missing(tmp_path, capsys):
    from orca_ops.cli import _project_report_model

    raw = {"as_of": "2026-12-19T00:00:00Z",
           "freshness": {"quality": "FRESHNESS_SENTINEL"},
           "metrics": [{"metric_id": "A01", "metric_version": "1", "window": "2026-12-19 SECRET_SENTINEL",
                        "n": 1, "d": 2, "status": "n/d", "checks": [{"check_id": "c1", "method": "field_eq",
                        "result": "PASS", "note": "CHECK_NOTE_SENTINEL"}]}],
           "errors": ["REPORT_ERROR_SENTINEL"]}
    projected = _project_report_model(raw)
    encoded = json.dumps(projected)
    for sentinel in ("FRESHNESS_SENTINEL", "SECRET_SENTINEL", "CHECK_NOTE_SENTINEL", "REPORT_ERROR_SENTINEL"):
        assert sentinel not in encoded
    assert projected["input_completeness"] == "partial_missing_data"
    assert "report.metrics.0.window" in projected["missing_dependencies"]
    assert "report.metrics.checks.0.note" in projected["missing_dependencies"]
    fixture = tmp_path / "report.json"
    fixture.write_text(json.dumps(raw), encoding="utf-8")
    assert main(["report", "--fixture", str(fixture), "--json"]) == 0
    output = capsys.readouterr().out
    for sentinel in ("FRESHNESS_SENTINEL", "SECRET_SENTINEL", "CHECK_NOTE_SENTINEL", "REPORT_ERROR_SENTINEL"):
        assert sentinel not in output
    assert "partial_missing_data" in output


@pytest.mark.parametrize(("day_read", "delivery_complete", "expected"), [
    (True, True, "PASS"),
    (False, True, "FAIL"),
    (True, False, "FAIL"),
    (None, True, "NOT_RUN"),
    (True, None, "NOT_RUN"),
    (1, True, "NOT_RUN"),
    (True, 1, "NOT_RUN"),
    ("omit", True, "NOT_RUN"),
    (True, "omit", "NOT_RUN"),
])
def test_t02_delivery_fields_survive_cli_archive_and_versioned_replay(
        tmp_path, capsys, day_read, delivery_complete, expected):
    from orca_ops.adapters.orca_cli import project_run

    data_root = tmp_path / "orca-ops"
    db_path = data_root / "data" / "ledger.sqlite"
    db_path.parent.mkdir(parents=True)
    db = init_db(db_path)
    raw_run = {
        "id": "t02-delivery-run", "automationId": "a87c384f-8137-4c31-bac7-71e76963b2de",
        "scheduledFor": "2020-01-02T01:00:00Z", "startedAt": "2020-01-02T01:01:00Z",
        "status": "completed", "trigger": "scheduled",
        "outputSnapshot": {"truncated": False, "dayDataRead": day_read,
                            "deliveryComplete": delivery_complete,
                            "content": "FREE_TEXT_SENTINEL"},
    }
    if day_read == "omit":
        raw_run["outputSnapshot"].pop("dayDataRead")
    if delivery_complete == "omit":
        raw_run["outputSnapshot"].pop("deliveryComplete")
    projected_run = project_run(raw_run)
    upsert_observations(db, [{**projected_run, "source_id": "run:t02-delivery-run",
                              "observed_at": "2020-01-02T01:01:00Z"}])
    db.execute("INSERT INTO collection_attempts VALUES(?,?,?,?,?,?,?)",
               ("prior-day", "a1", "2020-01-01T12:00:00Z", 1, 0, 0, 1))
    db.commit()
    db.close()

    assert main(["--config-dir", str(ROOT / "config"), "archive", "--data-root", str(data_root), "--json"]) == 0
    capsys.readouterr()
    archived = gzip.decompress((data_root / "data" / "archive" / "2020-01-02.jsonl.gz").read_bytes()).decode()
    assert "FREE_TEXT_SENTINEL" not in archived
    row = next(record["value"] for record in json.loads(archived)["records"]
               if record.get("kind") == "row" and record.get("table") == "observations")
    archived_payload = json.loads(row["payload_json"])
    for field, value in (("dayDataRead", day_read), ("deliveryComplete", delivery_complete)):
        if value == "omit" or value is None or type(value) is not bool:
            assert field not in archived_payload.get("outputSnapshot", {})
        else:
            assert archived_payload["outputSnapshot"][field] is value

    # The normal prose-rich metric config is intentionally archived as partial.
    # Make this synthetic replay fixture complete, as the existing replay fixtures do.
    manifest_path = data_root / "data" / "archive" / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in manifest["shards"]:
        shard_path = data_root / "data" / "archive" / entry["shard"]
        document = json.loads(gzip.decompress(shard_path.read_bytes()))
        document["missing_dependencies"] = []
        for record in document["records"]:
            if record["kind"] == "config":
                record["missing_dependencies"] = []
        raw_shard = (json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
        compressed_shard = gzip.compress(raw_shard, mtime=0)
        shard_path.write_bytes(compressed_shard)
        entry.update({"sha256": hashlib.sha256(raw_shard).hexdigest(),
                      "compressed_sha256": hashlib.sha256(compressed_shard).hexdigest(),
                      "missing_dependencies": [], "input_completeness": "complete"})
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    assert main(["--config-dir", str(ROOT / "config"), "replay", "--data-root", str(data_root),
                 "--start", "2020-01-01T16:00:00Z", "--end", "2020-01-02T16:00:00Z",
                 "--current-version", "--metric", "A04", "--window", "2020-01-02 Asia/Shanghai", "--json"]) == 0
    replayed = json.loads(capsys.readouterr().out)
    run_checks = {check["check_id"]: check["result"] for check in replayed["metric"]["checks"]
                  if check["evidence_refs"] == ["orca-run:t02-delivery-run"]}
    assert run_checks["day-data-read"] == ("NOT_RUN" if day_read == "omit" or day_read is None or type(day_read) is not bool else "PASS" if day_read else "FAIL")
    assert run_checks["delivery-complete"] == ("NOT_RUN" if delivery_complete == "omit" or delivery_complete is None or type(delivery_complete) is not bool else "PASS" if delivery_complete else "FAIL")
    assert (run_checks["day-data-read"] == "PASS" and run_checks["delivery-complete"] == "PASS") is (expected == "PASS")


def test_t02_json_content_bridge_archives_only_boolean_projection(tmp_path, capsys):
    from orca_ops.adapters.orca_cli import project_run

    data_root = tmp_path / "bridge-archive"
    db_path = data_root / "data" / "ledger.sqlite"
    db_path.parent.mkdir(parents=True)
    db = init_db(db_path)
    raw_run = {
        "id": "bridge-archive-run", "automationId": "a87c384f-8137-4c31-bac7-71e76963b2de",
        "scheduledFor": "2020-01-02T01:00:00Z", "startedAt": "2020-01-02T01:01:00Z",
        "status": "completed", "trigger": "scheduled",
        "outputSnapshot": {"truncated": False, "testSuitePassed": True, "testedCommit": "a" * 40,
                            "content": '{"dayDataRead":false,"deliveryComplete":false}'},
    }
    projected = project_run(raw_run)
    upsert_observations(db, [{**projected, "source_id": "run:bridge-archive-run",
                              "observed_at": "2020-01-02T01:01:00Z"}])
    db.execute("INSERT INTO collection_attempts VALUES(?,?,?,?,?,?,?)",
               ("prior-day", "a1", "2020-01-01T12:00:00Z", 1, 0, 0, 1))
    db.commit()
    saved = json.loads(rows(db, "observations")[0]["payload_json"])
    assert saved["outputSnapshot"]["dayDataRead"] is False
    assert saved["outputSnapshot"]["deliveryComplete"] is False
    assert saved["outputSnapshot"]["testSuitePassed"] is True
    assert saved["outputSnapshot"]["testedCommit"] == "a" * 40
    assert saved["outputSnapshot"]["dayDataReadReason"] == "none"
    assert saved["outputSnapshot"]["deliveryCompleteReason"] == "none"
    assert "content" not in saved["outputSnapshot"]
    db.close()

    assert main(["--config-dir", str(ROOT / "config"), "archive", "--data-root", str(data_root), "--json"]) == 0
    capsys.readouterr()
    archived = gzip.decompress((data_root / "data" / "archive" / "2020-01-02.jsonl.gz").read_bytes()).decode()
    assert '\\"dayDataRead\\":false' in archived
    assert '\\"deliveryComplete\\":false' in archived
    assert '\\"testSuitePassed\\":true' in archived
    assert '\\"testedCommit\\":\\"' + ("a" * 40) + '\\"' in archived
    assert '\\"dayDataReadReason\\":\\"none\\"' in archived
    assert '\\"deliveryCompleteReason\\":\\"none\\"' in archived
    assert "content" not in archived


def test_timezone_values_require_supported_zoneinfo(tmp_path):
    from orca_ops.archive import _safe_projected_value
    from orca_ops.cli import _project_report_model

    assert _safe_projected_value("timezone", "Asia/Shanghai") == "Asia/Shanghai"
    assert _safe_projected_value("timezone", "SECRET_SENTINEL") is None
    projected = _project_report_model({"metrics": [{"metric_id": "A01", "metric_version": "1",
        "window": "2026-12-19 SECRET_SENTINEL", "n": 1, "d": 1, "status": "n/d"}]})
    assert "SECRET_SENTINEL" not in json.dumps(projected)
    assert projected["input_completeness"] == "partial_missing_data"
    assert "report.metrics.0.window" in projected["missing_dependencies"]


def test_projection_field_types_and_identifier_syntax_are_strict(tmp_path):
    from orca_ops.archive import _safe_projected_value
    from orca_ops.cli import _project_report_model

    for key, value in (("source_id", 42), ("automation_id", True), ("metric_id", 9),
                       ("status", 1), ("observed_at", 123), ("n", "12"), ("enabled", "true")):
        assert _safe_projected_value(key, value) is None
    report = _project_report_model({"metrics": [{"metric_id": 9, "metric_version": "1", "window": "2026-12-19 UTC",
                                                  "n": "4", "d": 5, "as_of": 123, "status": "n/d"}]})
    metric = report["metrics"][0]
    assert "metric_id" not in metric and "n" not in metric and "as_of" not in metric
    assert metric["d"] == 5 and report["input_completeness"] == "partial_missing_data"


def test_source_and_acceptance_automation_ids_are_validated(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    upsert_observations(db, [{"id": "valid-id", "source_id": "SOURCE_ID_SENTINEL with spaces",
        "automationId": "a1", "observed_at": "2020-01-02T12:00:00Z", "status": "completed"}])
    db.close()
    config = _config(tmp_path)
    acceptance_path = config / "acceptance.toml"
    acceptance_path.write_text(acceptance_path.read_text(encoding="utf-8").replace(
        'automation_id = "a87c384f-8137-4c31-bac7-71e76963b2de"',
        'automation_id = "ACCEPTANCE_ID_SENTINEL with spaces"'), encoding="utf-8")
    archive = tmp_path / "archive"
    archive_eligible(db_path, config, archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    shard = gzip.decompress((archive / "2020-01-02.jsonl.gz").read_bytes()).decode()
    assert "SOURCE_ID_SENTINEL" not in shard and "ACCEPTANCE_ID_SENTINEL" not in shard
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z", current_version=True)
    assert result["status"] == "partial_missing_data"
    assert any("source_id" in item for item in result["missing_dependencies"])
    assert any("applies_to.automation_id" in item for item in result["missing_dependencies"])


def test_existing_manifest_unknown_text_key_is_rejected_without_rewrite(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive = tmp_path / "archive"
    config = _config(tmp_path)
    archive_eligible(db_path, config, archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    db = init_db(db_path)
    upsert_observations(db, [{"id": "later", "source_id": "run:later", "automationId": "a1",
        "observed_at": "2020-01-03T12:00:00Z", "status": "completed"}])
    db.close()
    manifest_path = archive / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["note"] = "MANIFEST_FREE_TEXT_SENTINEL"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    before = manifest_path.read_bytes()
    with pytest.raises(ArchiveError, match="compatible contract migration"):
        archive_eligible(db_path, config, archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert manifest_path.read_bytes() == before
    assert len(rows(init_db(db_path), "observations")) == 1


def test_hot_window_rows_are_not_archived(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    upsert_observations(db, [{"id": "new", "source_id": "run:new", "automationId": "a1",
                              "observed_at": "2020-02-20T12:00:00Z", "status": "completed"}])
    db.close()
    result = archive_eligible(db_path, _config(tmp_path), tmp_path / "archive",
                              as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert result["rows_archived"] == 0
    assert len(rows(init_db(db_path), "observations")) == 1


def test_replay_reports_missing_integrity_and_version_without_fallback(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    assert replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z")["status"] == "incomplete_inputs"
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                            executable_commit="different") ["status"] == "partial_missing_data"
    manifest_path = archive / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["shards"][0]["shard"] = "..\\ledger.sqlite"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                            current_version=True)["status"] == "integrity_failed"
    manifest["shards"][0]["shard"] = "2020-01-02.jsonl.gz"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    shard = archive / "2020-01-02.jsonl.gz"
    shard.write_bytes(shard.read_bytes() + b"corrupt")
    assert replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                            current_version=True)["status"] == "integrity_failed"


def test_replay_cli_requires_explicit_current_version_and_exposes_missing(tmp_path, capsys):
    result = main(["replay", "--data-root", str(tmp_path), "--start", "2020-01-02T00:00:00Z",
                   "--end", "2020-01-03T00:00:00Z", "--json"])
    assert result == 2
    assert json.loads(capsys.readouterr().out)["status"] == "incomplete_inputs"


def test_current_replay_executes_in_isolated_sqlite_without_mutating_production(tmp_path, capsys):
    db_path, _config_dir, archive = _replay_fixture(tmp_path)
    before = db_path.read_bytes()
    result = replay_current(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                           revision="current:test-revision")
    assert result["status"] == "replayed" and result["successful"] is True
    assert result["selected_version"] == "current" and result["revision"] == "current:test-revision"
    assert result["metric"]["d"] == 1 and result["metric"]["n"] == 1
    assert result["staged_rows"]["observations"] == 1
    assert db_path.read_bytes() == before
    cli_archive = tmp_path / "data" / "archive"
    cli_archive.parent.mkdir()
    shutil.copytree(archive, cli_archive)
    assert main(["replay", "--data-root", str(tmp_path), "--start", "2020-01-02T00:00:00Z",
                 "--end", "2020-01-03T00:00:00Z", "--current-version", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "replayed"
    assert db_path.read_bytes() == before


def test_historical_replay_is_unavailable_and_cli_does_not_fall_back(tmp_path, capsys, monkeypatch):
    _db_path, _config_dir, archive = _replay_fixture(tmp_path)
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z")
    assert result["status"] == "unavailable_version" and result["successful"] is False
    assert result["selected_version"] == "historical"
    cli_archive = tmp_path / "data" / "archive"
    cli_archive.parent.mkdir()
    shutil.copytree(archive, cli_archive)
    import orca_ops.cli as cli_module
    monkeypatch.setattr(cli_module, "replay_current", lambda *args, **kwargs: pytest.fail("current fallback invoked"))
    assert main(["replay", "--data-root", str(tmp_path), "--start", "2020-01-02T00:00:00Z",
                 "--end", "2020-01-03T00:00:00Z", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "unavailable_version"


def test_current_replay_preserves_partial_missing_computational_inputs(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive = tmp_path / "archive"
    archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    result = replay_current(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                           revision="current:test-revision")
    assert result["status"] == "partial_missing_data" and result["successful"] is False
    assert result["missing_dependencies"]


@pytest.mark.parametrize("corruption", ["missing", "wrong_type"])
def test_replay_rejects_self_consistent_archive_row_with_invalid_required_source_id(tmp_path, corruption):
    db_path, _config_dir, archive = _replay_fixture(tmp_path)
    before = db_path.read_bytes()
    shard_path = archive / "2020-01-02.jsonl.gz"
    document = json.loads(gzip.decompress(shard_path.read_bytes()))
    observation = next(record["value"] for record in document["records"]
                       if record.get("kind") == "row" and record.get("table") == "observations")
    if corruption == "missing":
        del observation["source_id"]
    else:
        observation["source_id"] = 17
    raw = (json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
    compressed = gzip.compress(raw, mtime=0)
    shard_path.write_bytes(compressed)
    manifest_path = archive / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = manifest["shards"][0]
    entry["sha256"] = hashlib.sha256(raw).hexdigest()
    entry["compressed_sha256"] = hashlib.sha256(compressed).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    result = replay_current(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                           revision="current:malformed-row")
    assert result["status"] == "integrity_failed" and result["successful"] is False
    assert db_path.read_bytes() == before


def test_replay_keeps_declared_optional_computational_omission_partial(tmp_path):
    _db_path, _config_dir, archive = _replay_fixture(tmp_path)
    shard_path = archive / "2020-01-02.jsonl.gz"
    document = json.loads(gzip.decompress(shard_path.read_bytes()))
    document["records"].append({"kind": "row", "table": "metric_results", "value": {
        "result_id": "a" * 64, "metric_id": "A01", "metric_version": "1.0", "n": 1, "d": 1,
        "status": "n/d", "as_of": "2020-01-02T00:00:00Z", "unknown_count": 0,
        "supersedes": None, "not_run_count": 0, "blocked_count": 0}})
    document["missing_dependencies"] = ["metric_results.window"]
    raw = (json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
    compressed = gzip.compress(raw, mtime=0)
    shard_path.write_bytes(compressed)
    manifest_path = archive / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = manifest["shards"][0]
    entry.update({"sha256": hashlib.sha256(raw).hexdigest(), "compressed_sha256": hashlib.sha256(compressed).hexdigest(),
                  "row_count": entry["row_count"] + 1, "record_types": sorted(set(entry["record_types"]) | {"metric_results"}),
                  "missing_dependencies": ["metric_results.window"], "input_completeness": "partial_missing_data"})
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    result = replay_current(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                           revision="current:partial-row")
    assert result["status"] == "partial_missing_data" and result["successful"] is False
    assert result["missing_dependencies"] == ["metric_results.window"]


def test_backup_cli_snapshots_online_ledger_and_restore_cli_recovers_archive_batch(tmp_path, capsys):
    root, ledger, archive = _backup_fixture(tmp_path)
    live_connection = sqlite3.connect(ledger)
    try:
        source_db = init_db(ledger)
        expected_rows = {table: rows(source_db, table) for table in (
            "observations", "collection_attempts", "expected_occurrences", "metric_results")}
        marker_rows = [tuple(row) for row in source_db.execute(
            "SELECT marker_id,contract_version,shard_name,archived_at,cutoff_utc,row_count,sha256 FROM archive_markers ORDER BY shard_name")]
        contract_version = source_db.execute("SELECT contract_version FROM archive_contract WHERE singleton=1").fetchone()[0]
        source_db.close()
        backup_dir = root / "data" / "backups" / "backup-batch"
        assert main(["--db", str(ledger), "backup", "--data-root", str(root),
                     "--destination", str(backup_dir), "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "ok"
    finally:
        live_connection.close()

    package_manifest = json.loads((backup_dir / "backup-manifest-v1.json").read_text(encoding="utf-8"))
    assert package_manifest["format_version"] == 1
    assert package_manifest["content_refs"]["archive_manifest"] == "archive/manifest-v1.json"
    assert package_manifest["content_refs"]["archive_shards"]
    assert package_manifest["version_refs"]["source_commits"]
    assert package_manifest["version_refs"]["config_hashes"]
    assert {entry["path"] for entry in package_manifest["files"]} == {
        "ledger.sqlite", "archive/manifest-v1.json", *package_manifest["content_refs"]["archive_shards"]}
    for entry in package_manifest["files"]:
        content = (backup_dir / entry["path"]).read_bytes()
        assert len(content) == entry["size_bytes"]
        assert hashlib.sha256(content).hexdigest() == entry["sha256"]
    target = tmp_path / "restored-profile"
    assert main(["restore", "--backup", str(backup_dir), "--target-root", str(target), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ok"
    restored_db = init_db(target / "data" / "ledger.sqlite")
    assert {table: rows(restored_db, table) for table in expected_rows} == expected_rows
    assert [tuple(row) for row in restored_db.execute(
        "SELECT marker_id,contract_version,shard_name,archived_at,cutoff_utc,row_count,sha256 FROM archive_markers ORDER BY shard_name")] == marker_rows
    assert restored_db.execute("SELECT contract_version FROM archive_contract WHERE singleton=1").fetchone()[0] == contract_version
    restored_db.close()
    assert (target / "data" / "archive" / "manifest-v1.json").read_bytes() == (archive / "manifest-v1.json").read_bytes()
    assert [(path.name, path.read_bytes()) for path in sorted((target / "data" / "archive").glob("*.jsonl.gz"))] == [
        (path.name, path.read_bytes()) for path in sorted(archive.glob("*.jsonl.gz"))]


@pytest.mark.parametrize("damage", ["corrupt", "incomplete"])
def test_restore_rejects_damaged_or_incomplete_batch_without_changing_source_or_target(tmp_path, damage):
    root, ledger, _archive = _backup_fixture(tmp_path)
    backup_dir = root / "data" / "backups" / "backup-batch"
    assert main(["--db", str(ledger), "backup", "--data-root", str(root),
                 "--destination", str(backup_dir), "--json"]) == 0
    manifest = json.loads((backup_dir / "backup-manifest-v1.json").read_text(encoding="utf-8"))
    shard = backup_dir / manifest["content_refs"]["archive_shards"][0]
    if damage == "corrupt":
        shard.write_bytes(shard.read_bytes() + b"tamper")
    else:
        shard.unlink()
    before = {path.relative_to(backup_dir).as_posix(): path.read_bytes()
              for path in backup_dir.rglob("*") if path.is_file()}
    target = tmp_path / "restore-target"
    with pytest.raises(ArchiveError):
        from orca_ops.backup import restore_backup
        restore_backup(backup_dir, target)
    assert not target.exists()
    after = {path.relative_to(backup_dir).as_posix(): path.read_bytes()
             for path in backup_dir.rglob("*") if path.is_file()}
    assert after == before


def test_backup_destination_must_be_contained_in_data_backups(tmp_path, capsys):
    root, ledger, _archive = _backup_fixture(tmp_path)
    outside = tmp_path / "outside-backup"
    before_rows = rows(init_db(ledger), "observations")
    assert main(["--db", str(ledger), "backup", "--data-root", str(root),
                 "--destination", str(outside), "--json"]) == 2
    assert "inside data/backups" in capsys.readouterr().err
    assert not outside.exists()
    assert rows(init_db(ledger), "observations") == before_rows
    assert list((root / "data" / "backups").iterdir()) == []


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows ACL guard")
def test_backup_rejects_unsafe_backups_root_acl_before_staging(tmp_path, monkeypatch):
    root, ledger, _archive = _backup_fixture(tmp_path)
    backups = root / "data" / "backups"
    backups.mkdir(exist_ok=True)
    target = backups / "new-batch"
    import orca_ops.backup as backup_module

    def reject_backups_root(path, *, kind="data path"):
        if path == backups:
            raise ArchiveError("backups root ACL rejected")

    monkeypatch.setattr(backup_module, "_validate_windows_acl", reject_backups_root)
    with pytest.raises(ArchiveError, match="backups root ACL rejected"):
        backup_module.create_backup(root, target, ledger_path=ledger)
    assert not target.exists()
    assert list(backups.iterdir()) == []


@pytest.mark.parametrize("operation", ["backup", "restore"])
@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows ACL guard")
def test_acl_failure_does_not_publish_sensitive_backup_or_restore_files(tmp_path, monkeypatch, operation):
    root, ledger, _archive = _backup_fixture(tmp_path)
    backup_dir = root / "data" / "backups" / "backup-batch"
    backup_contents = None
    if operation == "restore":
        assert main(["--db", str(ledger), "backup", "--data-root", str(root),
                     "--destination", str(backup_dir), "--json"]) == 0
        backup_contents = {path.relative_to(backup_dir).as_posix(): path.read_bytes()
                           for path in backup_dir.rglob("*") if path.is_file()}
    ledger_before = ledger.read_bytes()
    import orca_ops.backup as backup_module

    def reject_stage_acl(path, *, kind="data path", parent_path=None):
        if kind == f"{operation} staging directory":
            raise ArchiveError("staging ACL rejected")

    monkeypatch.setattr(backup_module, "_validate_windows_acl", reject_stage_acl)
    if operation == "backup":
        target = root / "data" / "backups" / "new-batch"
        with pytest.raises(ArchiveError, match="staging ACL rejected"):
            backup_module.create_backup(root, target, ledger_path=ledger)
        assert not target.exists()
        assert list((root / "data" / "backups").iterdir()) == []
        assert ledger.read_bytes() == ledger_before
    else:
        target = tmp_path / "restored-profile"
        with pytest.raises(ArchiveError, match="staging ACL rejected"):
            backup_module.restore_backup(backup_dir, target)
        assert not target.exists()
        assert not list(tmp_path.glob(".orca-ops-restore-*"))
        assert {path.relative_to(backup_dir).as_posix(): path.read_bytes()
                for path in backup_dir.rglob("*") if path.is_file()} == backup_contents


def test_archive_cli_uses_data_root_and_isolates_acl_side_effects(tmp_path, capsys, monkeypatch):
    import orca_ops.archive as archive_module

    monkeypatch.setattr(archive_module, "_restrict_windows_acl", lambda _path: None)
    root = tmp_path / "profile"
    ledger = root / "data" / "ledger.sqlite"
    ledger.parent.mkdir(parents=True)
    _seed(ledger)
    assert main(["--config-dir", str(_config(tmp_path)), "archive", "--data-root", str(root), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["rows_archived"] == 2
    assert (root / "data" / "backups").is_dir()


def test_archive_schema_contract_is_idempotently_initialized(tmp_path):
    db = init_db(tmp_path / "ledger.sqlite")
    init_archive_schema(db)
    init_archive_schema(db)
    assert db.execute("SELECT contract_version FROM archive_contract WHERE singleton=1").fetchone()[0] == 1
    db.close()


def test_archive_delete_failure_leaves_hot_rows_and_retry_reconciles_orphan(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    db = sqlite3.connect(db_path)
    db.execute("CREATE TRIGGER stop_archive_delete BEFORE DELETE ON observations BEGIN SELECT RAISE(ABORT, 'blocked'); END")
    db.commit()
    db.close()
    archive = tmp_path / "archive"
    with pytest.raises(sqlite3.IntegrityError):
        archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert len(rows(init_db(db_path), "observations")) == 1
    db = sqlite3.connect(db_path)
    db.execute("DROP TRIGGER stop_archive_delete")
    db.commit()
    db.close()
    assert archive_eligible(db_path, _config(tmp_path), archive,
                             as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))["rows_archived"] == 2
    assert rows(init_db(db_path), "observations") == []


def test_orphan_recovery_rejects_tampered_config_records(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    db = sqlite3.connect(db_path)
    db.execute("CREATE TRIGGER stop_archive_delete BEFORE DELETE ON observations BEGIN SELECT RAISE(ABORT, 'blocked'); END")
    db.commit()
    db.close()
    config = _config(tmp_path)
    archive = tmp_path / "archive"
    with pytest.raises(sqlite3.IntegrityError):
        archive_eligible(db_path, config, archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    shard = archive / "2020-01-02.jsonl.gz"
    doc = json.loads(gzip.decompress(shard.read_bytes()))
    doc["records"][-1]["value"] = {"tampered": "yes"}
    shard.write_bytes(gzip.compress(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()))
    db = sqlite3.connect(db_path)
    db.execute("DROP TRIGGER stop_archive_delete")
    db.commit()
    db.close()
    with pytest.raises(ArchiveError, match="orphan archive shard"):
        archive_eligible(db_path, config, archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert len(rows(init_db(db_path), "observations")) == 1


def test_orphan_recovery_rejects_tampered_manifest_config_hashes(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    db = sqlite3.connect(db_path)
    db.execute("CREATE TRIGGER stop_archive_delete BEFORE DELETE ON observations BEGIN SELECT RAISE(ABORT, 'blocked'); END")
    db.commit()
    db.close()
    config = _config(tmp_path)
    archive = tmp_path / "archive"
    with pytest.raises(sqlite3.IntegrityError):
        archive_eligible(db_path, config, archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    manifest_path = archive / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["shards"][0]["config_hashes"]["metrics.toml"] = "wrong"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    db = sqlite3.connect(db_path)
    db.execute("DROP TRIGGER stop_archive_delete")
    db.commit()
    db.close()
    with pytest.raises(ArchiveError, match="manifest entry"):
        archive_eligible(db_path, config, archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert len(rows(init_db(db_path), "observations")) == 1


def test_concurrent_archives_serialize_manifest_and_deletion(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    config = _config(tmp_path)
    archive = tmp_path / "archive"
    with ThreadPoolExecutor(max_workers=2) as pool:
        outputs = list(pool.map(lambda _: archive_eligible(db_path, config, archive,
                         as_of=datetime(2020, 3, 1, tzinfo=timezone.utc)), range(2)))
    assert sum(item["rows_archived"] for item in outputs) == 2
    manifest = json.loads((archive / "manifest-v1.json").read_text(encoding="utf-8"))
    assert len(manifest["shards"]) == 1


def test_concurrent_first_time_schema_initialization_on_empty_ledger(tmp_path):
    db_path = tmp_path / "empty.sqlite"
    sqlite3.connect(db_path).close()
    config = _config(tmp_path)
    archive = tmp_path / "archive"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: archive_eligible(db_path, config, archive), range(2)))
    assert [result["rows_archived"] for result in results] == [0, 0]
    db = sqlite3.connect(db_path)
    assert db.execute("SELECT contract_version FROM archive_contract WHERE singleton=1").fetchone()[0] == 1
    db.close()


def test_replay_malformed_json_shape_is_integrity_failure(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "manifest-v1.json").write_text("[]", encoding="utf-8")
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z")
    assert result == {"status": "integrity_failed", "missing": [], "successful": False}


def test_replay_malformed_shard_entry_is_integrity_failure(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "manifest-v1.json").write_text(json.dumps({"contract_version": 1, "shards": [7]}), encoding="utf-8")
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z")
    assert result == {"status": "integrity_failed", "missing": [], "successful": False}


def test_reparse_path_is_rejected(tmp_path):
    from orca_ops.archive import _canonical_directory

    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "jump"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(ArchiveError, match="reparse"):
        _canonical_directory(link, allow_missing=False)


def test_existing_broad_windows_acl_fails_closed(monkeypatch, tmp_path):
    import orca_ops.archive as archive_module

    current, system, admins, broad = "S-1-5-21-1", "S-1-5-18", "S-1-5-32-544", "S-1-1-0"
    monkeypatch.setattr(archive_module.os, "name", "nt")
    monkeypatch.setattr(archive_module, "_windows_acl_snapshot", lambda _path: {
        "currentSid": current, "ownerSid": current, "protected": True,
        "access": [{"sid": sid, "inherited": False, "type": "Allow", "rights": 0x1F01FF}
                   for sid in (current, system, admins, broad)]})
    with pytest.raises(ArchiveError, match="ACL is not restricted"):
        _validate_windows_acl(tmp_path)


@pytest.mark.parametrize("filename", ["manifest-v1.json", "2020-01-02.jsonl.gz", "ledger.sqlite"])
def test_existing_broad_file_dacl_fails_closed(monkeypatch, tmp_path, filename):
    file_path = tmp_path / filename
    file_path.write_bytes(b"fixture")
    current, system, admins, broad = "S-1-5-21-1", "S-1-5-18", "S-1-5-32-544", "S-1-1-0"
    monkeypatch.setattr("orca_ops.archive._windows_acl_snapshot", lambda _path: {
        "currentSid": current, "ownerSid": current, "protected": True,
        "access": [{"sid": sid, "inherited": False, "type": "Allow", "rights": 0x1F01FF}
                   for sid in (current, system, admins, broad)]})
    with pytest.raises(ArchiveError, match="ACL is not restricted"):
        _validate_windows_acl(file_path, kind="archive file")


def test_created_explicit_principal_acl_model_passes_validator(monkeypatch, tmp_path):
    import orca_ops.archive as archive_module

    current, system, admins = "S-1-5-21-1", "S-1-5-18", "S-1-5-32-544"
    generated_model = {"currentSid": current, "ownerSid": current, "protected": True,
                       "access": [{"sid": sid, "inherited": False, "type": "Allow", "rights": 0x1F01FF}
                                  for sid in (current, system, admins)]}
    monkeypatch.setattr(archive_module, "_windows_acl_snapshot", lambda _path: generated_model)
    file_path = tmp_path / "modelled.txt"
    file_path.write_text("fixture", encoding="utf-8")
    _validate_windows_acl(file_path)


def test_safe_inherited_acl_model_passes_validator(monkeypatch, tmp_path):
    import orca_ops.archive as archive_module

    current, system, admins = "S-1-5-21-1", "S-1-5-18", "S-1-5-32-544"
    parent, child = tmp_path / "parent", tmp_path / "child.txt"
    parent.mkdir()
    child.write_text("fixture", encoding="utf-8")
    parent_model = {"currentSid": current, "ownerSid": current, "protected": True,
                    "access": [{"sid": sid, "inherited": False, "type": "Allow", "rights": 0x1F01FF}
                               for sid in (current, system, admins)]}
    child_model = {"currentSid": current, "ownerSid": current, "protected": False,
                   "access": [{"sid": sid, "inherited": True, "type": "Allow", "rights": 0x1F01FF}
                              for sid in (current, system, admins)]}
    monkeypatch.setattr(archive_module, "_windows_acl_snapshot", lambda path: parent_model if Path(path) == parent else child_model)
    _validate_windows_acl(child, parent_path=parent)


def test_unprotected_acl_without_controlled_parent_fails(monkeypatch, tmp_path):
    import orca_ops.archive as archive_module

    current, system, admins = "S-1-5-21-1", "S-1-5-18", "S-1-5-32-544"
    monkeypatch.setattr(archive_module, "_windows_acl_snapshot", lambda _path: {
        "currentSid": current, "ownerSid": current, "protected": False,
        "access": [{"sid": sid, "inherited": True, "type": "Allow", "rights": 0x1F01FF}
                   for sid in (current, system, admins)]})
    with pytest.raises(ArchiveError, match="ACL is not restricted"):
        _validate_windows_acl(tmp_path)


@pytest.mark.skipif(__import__("os").name != "nt", reason="native Windows security APIs")
def test_native_windows_acl_snapshot_reads_current_token_and_temp_directory(tmp_path, monkeypatch):
    monkeypatch.undo()
    sid = _current_windows_sid()
    snapshot = _windows_acl_snapshot(tmp_path)
    assert sid.startswith("S-")
    assert snapshot["currentSid"] == sid
    assert snapshot["ownerSid"].startswith("S-")
    assert isinstance(snapshot["protected"], bool)
    assert isinstance(snapshot["access"], list)


@pytest.mark.skipif(__import__("os").name != "nt", reason="native Windows ACL mutation")
def test_native_acl_restriction_model_on_disposable_directory(tmp_path, monkeypatch):
    monkeypatch.undo()
    import orca_ops.archive as archive_module

    archive_module._restrict_windows_acl(tmp_path)
    snapshot = archive_module._windows_acl_snapshot(tmp_path)
    archive_module._validate_windows_acl(tmp_path)
    assert snapshot["ownerSid"] in {snapshot["currentSid"], "S-1-5-18", "S-1-5-32-544"}
    assert {entry["sid"] for entry in snapshot["access"]} == {
        snapshot["currentSid"], "S-1-5-18", "S-1-5-32-544"}


def test_invalid_utc_day_entry_is_integrity_failure(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    item = {"utc_day": "not-a-day", "shard": "not-a-day.jsonl.gz", "sha256": "x",
            "compressed_sha256": "y", "row_count": 1, "source_commit": "commit"}
    (archive / "manifest-v1.json").write_text(json.dumps({"contract_version": 1, "shards": [item]}), encoding="utf-8")
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z")
    assert result["status"] == "integrity_failed"


def test_replay_rejects_manifest_source_commit_mismatch(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive = tmp_path / "archive"
    archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    path = archive / "manifest-v1.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["shards"][0]["source_commit"] = "different-commit"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                              current_version=True)
    assert result["status"] == "integrity_failed"


def test_replay_rejects_manifest_record_type_mismatch(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive = tmp_path / "archive"
    archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    path = archive / "manifest-v1.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["shards"][0]["record_types"] = ["not_a_ledger_table"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                              current_version=True)
    assert result["status"] == "integrity_failed"


def test_replay_rejects_self_consistent_unknown_table_type(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive = tmp_path / "archive"
    archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    shard = archive / "2020-01-02.jsonl.gz"
    doc = json.loads(gzip.decompress(shard.read_bytes()))
    row = next(record for record in doc["records"] if record["kind"] == "row")
    row["table"] = "attacker_table"
    raw = (json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
    compressed = gzip.compress(raw, mtime=0)
    shard.write_bytes(compressed)
    manifest_path = archive / "manifest-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = manifest["shards"][0]
    entry["record_types"] = ["attacker_table"]
    entry["sha256"] = hashlib.sha256(raw).hexdigest()
    entry["compressed_sha256"] = hashlib.sha256(compressed).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    result = replay_preflight(archive, start="2020-01-02T00:00:00Z", end="2020-01-03T00:00:00Z",
                              current_version=True)
    assert result["status"] == "integrity_failed"


def test_archive_validates_ledger_file_acl_before_sqlite_access(tmp_path, monkeypatch):
    import orca_ops.archive as archive_module

    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    seen = []
    real_validator = _validate_windows_acl
    monkeypatch.setattr(archive_module, "_validate_windows_acl",
                        lambda path, **kwargs: (seen.append(Path(path)), real_validator(path, **kwargs))[1])
    archive_eligible(db_path, _config(tmp_path), tmp_path / "archive",
                      as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert db_path in seen


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows ledger DACL guard")
def test_ledger_open_fails_closed_on_broad_file_dacl(tmp_path, monkeypatch):
    import orca_ops.archive as archive_module

    monkeypatch.undo()
    db_path = tmp_path / "ledger.sqlite"
    sqlite3.connect(db_path).close()
    monkeypatch.setattr(archive_module, "_windows_acl_snapshot", lambda _path: {
        "currentSid": "S-1-5-21-1", "ownerSid": "S-1-5-21-1", "protected": False,
        "access": [{"sid": "S-1-1-0", "inherited": True, "type": "Allow", "rights": 0x1F01FF}]})
    with pytest.raises(ArchiveError, match="SQLite ledger file ACL"):
        open_ledger(db_path)


def test_fixed_manifest_temp_collision_is_preserved(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive = tmp_path / "archive"
    archive.mkdir()
    collision = archive / ".manifest-v1.tmp"
    collision.write_text("keep", encoding="utf-8")
    archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert collision.read_text(encoding="utf-8") == "keep"
    assert (archive / "manifest-v1.json").is_file()


def test_manifest_symlink_is_rejected_without_touching_target(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive = tmp_path / "archive"
    archive.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("outside", encoding="utf-8")
    manifest = archive / "manifest-v1.json"
    try:
        manifest.symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(ArchiveError, match="symlink or reparse"):
        archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert outside.read_text(encoding="utf-8") == "outside"
    assert len(rows(init_db(db_path), "observations")) == 1


def test_dangling_manifest_symlink_is_rejected_without_creating_target(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    archive = tmp_path / "archive"
    archive.mkdir()
    outside = tmp_path / "outside-not-created.json"
    manifest = archive / "manifest-v1.json"
    try:
        manifest.symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(ArchiveError, match="symlink or reparse"):
        archive_eligible(db_path, _config(tmp_path), archive, as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert manifest.is_symlink()
    assert not outside.exists()
    assert len(rows(init_db(db_path), "observations")) == 1


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows file DACL integration")
def test_broad_ledger_file_dacl_stops_before_sqlite_connect(tmp_path, monkeypatch):
    import orca_ops.archive as archive_module

    db_path = tmp_path / "ledger.sqlite"
    _seed(db_path)
    original = archive_module._validate_windows_acl
    reached = []

    def reject_ledger(path, **kwargs):
        if Path(path) == db_path:
            reached.append(Path(path))
            raise ArchiveError("SQLite ledger file ACL rejected")
        return original(path, **kwargs)

    monkeypatch.setattr(archive_module, "_validate_windows_acl", reject_ledger)
    with pytest.raises(ArchiveError, match="SQLite ledger file ACL"):
        archive_eligible(db_path, _config(tmp_path), tmp_path / "archive",
                         as_of=datetime(2020, 3, 1, tzinfo=timezone.utc))
    assert reached == [db_path]
