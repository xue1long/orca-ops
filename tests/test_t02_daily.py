from __future__ import annotations

import gzip
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

import orca_ops.archive as archive_module
import orca_ops.cli as cli_module
from orca_ops.adapters.orca_cli import CollectedRuns, project_run
from orca_ops.cli import main
from orca_ops.storage import init_db, rows

ROOT = Path(__file__).resolve().parents[1]
PILOT_ID = "a87c384f-8137-4c31-bac7-71e76963b2de"
MD_SUFFIX = "." + "md"


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        value = cls(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)


def _epoch_ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def test_project_run_only_keeps_exact_delivery_booleans_and_drops_body():
    sentinel = "PRIVATE_BODY_SENTINEL"
    projected = project_run({
        "id": "r1", "startedAt": "2026-12-19T00:00:00Z",
        "outputSnapshot": {"truncated": False, "dayDataRead": "true",
                            "deliveryComplete": None,
                            "content": json.dumps({"dayDataRead": True, "deliveryComplete": False})},
    })
    assert projected["outputSnapshot"]["dayDataRead"] is True
    assert projected["outputSnapshot"]["deliveryComplete"] is False
    assert "content" not in projected["outputSnapshot"]
    assert sentinel not in json.dumps(projected)
    private_only = project_run({"id": "r2", "outputSnapshot": {"content": sentinel}})
    assert sentinel not in json.dumps(private_only)


def test_project_run_accepts_only_closed_test_suite_result_contract():
    commit = "a" * 40
    projected = project_run({"id": "qa-run", "outputSnapshot": {
        "content": json.dumps({"testSuitePassed": True, "testedCommit": commit})}})
    assert projected["outputSnapshot"]["testSuitePassed"] is True
    assert projected["outputSnapshot"]["testedCommit"] == commit
    assert "content" not in projected["outputSnapshot"]

    malformed = project_run({"id": "qa-run-invalid", "outputSnapshot": {
        "content": json.dumps({"testSuitePassed": True, "testedCommit": commit, "note": "BODY_SENTINEL"})}})
    assert "testSuitePassed" not in malformed.get("outputSnapshot", {})
    assert "testedCommit" not in malformed.get("outputSnapshot", {})
    assert "BODY_SENTINEL" not in json.dumps(malformed)


def test_project_run_reason_enums_are_closed_and_legacy_absence_is_explained():
    projected = project_run({"id": "legacy-missing", "outputSnapshot": {"truncated": False}})
    assert projected["outputSnapshot"]["dayDataReadReason"] == "not_emitted"
    assert projected["outputSnapshot"]["deliveryCompleteReason"] == "not_emitted"
    raw = {"id": "reason-bridge", "outputSnapshot": {"content": json.dumps({
        "dayDataRead": False, "deliveryComplete": True,
        "dayDataReadReason": "producer_failed", "deliveryCompleteReason": "none"})}}
    got = project_run(raw)["outputSnapshot"]
    assert got["dayDataRead"] is False and got["dayDataReadReason"] == "producer_failed"
    assert got["deliveryComplete"] is True and got["deliveryCompleteReason"] == "none"
    invalid = project_run({"id": "bad-reason", "outputSnapshot": {"content": json.dumps({
        "dayDataRead": True, "deliveryComplete": True,
        "dayDataReadReason": "private free text", "deliveryCompleteReason": "none"})}})
    assert invalid["outputSnapshot"]["dayDataReadReason"] == "invalid_output"
    assert "private free text" not in json.dumps(invalid)


@pytest.fixture
def pilot_cli(monkeypatch, tmp_path):
    monkeypatch.setattr(cli_module, "datetime", FixedDateTime)
    monkeypatch.setattr(archive_module, "_windows_acl_snapshot", lambda _path: {
        "currentSid": "S-1-5-21-1", "ownerSid": "S-1-5-21-1", "protected": True,
        "access": []})
    monkeypatch.setattr(archive_module, "_validate_windows_acl", lambda *_a, **_k: None)
    monkeypatch.setattr(archive_module, "_restrict_windows_acl", lambda *_a, **_k: None)
    config = tmp_path / "config"
    shutil.copytree(ROOT / "config", config)
    report_dir = tmp_path / "reports"
    db_path = tmp_path / "data" / "ledger.sqlite"
    return config, report_dir, db_path


def test_pilot_daily_today_window_idempotency_privacy_and_archive(pilot_cli, monkeypatch, tmp_path, capsys):
    config, report_dir, db_path = pilot_cli
    sentinel = "PRIVATE_BODY_SENTINEL"
    records = [
        {"id": "early", "startedAt": _epoch_ms("2026-12-18T15:59:59Z"),
         "outputSnapshot": {"dayDataRead": True, "deliveryComplete": True, "content": sentinel}},
        {"id": "first", "startedAt": _epoch_ms("2026-12-19T00:00:00Z"),
         "outputSnapshot": {"dayDataRead": True, "deliveryComplete": True, "content": sentinel}},
        {"id": "last", "startedAt": "2026-12-19T15:59:59Z",
         "outputSnapshot": {"dayDataRead": False, "deliveryComplete": "yes", "content": sentinel}},
        {"id": "missing", "startedAt": "2026-12-19T15:00:00Z",
         "outputSnapshot": {"truncated": False, "content": sentinel}},
        {"id": "late", "startedAt": _epoch_ms("2026-12-19T16:00:00Z"),
         "outputSnapshot": {"dayDataRead": True, "deliveryComplete": True, "content": sentinel}},
    ]
    projected = [project_run(record) for record in records]
    monkeypatch.setattr(cli_module, "collect_runs", lambda _aid: CollectedRuns(projected, truncated=False, pages_fetched=1))
    args = ["--config-dir", str(config), "--db", str(db_path), "pilot-daily", "--report-dir", str(report_dir), "--json"]
    assert main(args) == 0
    first_result = json.loads(capsys.readouterr().out)
    assert first_result["status"] == "complete" and first_result["runs"] == 3
    assert first_result["unassigned_runs"] == 0
    assert first_result["dayDataRead"] == {"true": 1, "false": 1, "not_run": 1}
    assert first_result["deliveryComplete"] == {"true": 1, "false": 0, "not_run": 2}
    assert first_result["not_run_patterns"] == {
        "both": 1, "day_data_read_only": 0,
        "delivery_complete_only": 1, "neither": 1}
    assert first_result["not_run_reasons"] == {
        "dayDataRead": {"invalid_output": 1},
        "deliveryComplete": {"invalid_output": 1, "invalid_value": 1}}
    assert main(args) == 0
    second_result = json.loads(capsys.readouterr().out)
    assert second_result["observations_upserted"] == 3
    db = init_db(db_path)
    saved = rows(db, "observations")
    db.close()
    assert len(saved) == 3
    encoded = json.dumps(saved) + report_dir.joinpath("pilot-hourly-2026-12-19" + MD_SUFFIX).read_text(encoding="utf-8")
    assert sentinel not in encoded and '"content"' not in encoded
    report_text = report_dir.joinpath("pilot-hourly-2026-12-19" + MD_SUFFIX).read_text(encoding="utf-8")
    assert "两项均无有效布尔值 1" in report_text
    assert "仅 deliveryComplete 缺少 1" in report_text
    assert '"invalid_output": 1' in report_text and '"invalid_value": 1' in report_text

    monkeypatch.setattr(archive_module, "_windows_acl_snapshot", lambda _path: {
        "currentSid": "S-1-5-21-1", "ownerSid": "S-1-5-21-1", "protected": True,
        "access": []})
    monkeypatch.setattr(archive_module, "_validate_windows_acl", lambda *_a, **_k: None)
    monkeypatch.setattr(archive_module, "_restrict_windows_acl", lambda *_a, **_k: None)
    data_root = tmp_path / "archive-root"
    archive_db = data_root / "data" / "ledger.sqlite"
    archive_db.parent.mkdir(parents=True)
    shutil.copyfile(db_path, archive_db)
    real_archive = archive_module.archive_eligible
    monkeypatch.setattr(cli_module, "archive_eligible", lambda dbp, cfg, out: real_archive(
        dbp, cfg, out, as_of=datetime(2027, 6, 1, tzinfo=timezone.utc)))
    assert main(["--config-dir", str(config), "--db", str(archive_db), "archive",
                 "--data-root", str(data_root), "--json"]) == 0
    archived = json.loads(capsys.readouterr().out)
    assert archived["rows_archived"] >= 3
    shard = data_root / "data" / "archive" / "2026-12-19.jsonl.gz"
    blob = gzip.decompress(shard.read_bytes()).decode("utf-8")
    assert sentinel not in blob and '"content"' not in blob
    document = json.loads(blob)
    run_rows = [item["value"] for item in document["records"]
                if item.get("kind") == "row" and item.get("table") == "observations"]
    payloads = [json.loads(row["payload_json"]) for row in run_rows]
    assert {payload["outputSnapshot"].get("dayDataRead") for payload in payloads} == {True, False, None}


def test_pilot_daily_read_failure_never_reports_complete(pilot_cli, monkeypatch, capsys):
    config, report_dir, db_path = pilot_cli
    monkeypatch.setattr(cli_module, "collect_runs", lambda _aid: (_ for _ in ()).throw(RuntimeError("source unavailable")))
    assert main(["--config-dir", str(config), "--db", str(db_path), "pilot-daily", "--report-dir", str(report_dir), "--json"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "partial" and result["collection_failed"] is True
    assert not report_dir.exists() and db_path.exists()
    db = init_db(db_path)
    attempts = rows(db, "collection_attempts")
    db.close()
    assert len(attempts) == 1 and attempts[0]["failed"] == 1


def test_pilot_daily_invalid_started_at_is_visible_and_not_complete(pilot_cli, monkeypatch, capsys):
    config, report_dir, db_path = pilot_cli
    monkeypatch.setattr(cli_module, "collect_runs", lambda _aid: CollectedRuns([
        project_run({"id": "bad-time", "startedAt": "not-a-timestamp"})], truncated=False, pages_fetched=1))
    args = ["--config-dir", str(config), "--db", str(db_path), "pilot-daily", "--report-dir", str(report_dir), "--json"]
    assert main(args) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "partial" and result["unassigned_runs"] == 1
    assert result["runs"] == 0


def test_pilot_daily_ledger_write_failure_never_reports_complete(pilot_cli, monkeypatch, capsys):
    config, report_dir, db_path = pilot_cli
    monkeypatch.setattr(cli_module, "collect_runs", lambda _aid: CollectedRuns([], truncated=False, pages_fetched=1))
    monkeypatch.setattr(cli_module, "init_db", lambda _path: (_ for _ in ()).throw(OSError("disk unavailable")))
    assert main(["--config-dir", str(config), "--db", str(db_path), "pilot-daily", "--report-dir", str(report_dir), "--json"]) == 2
    assert capsys.readouterr().out == ""
    assert not report_dir.exists()


def test_pilot_daily_report_write_failure_never_reports_complete(pilot_cli, monkeypatch, capsys):
    config, report_dir, db_path = pilot_cli
    monkeypatch.setattr(cli_module, "collect_runs", lambda _aid: CollectedRuns([], truncated=False, pages_fetched=1))
    monkeypatch.setattr(Path, "replace", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("report unavailable")))
    assert main(["--config-dir", str(config), "--db", str(db_path), "pilot-daily", "--report-dir", str(report_dir), "--json"]) == 2
    assert capsys.readouterr().out == ""
    assert not (report_dir / ("pilot-hourly-2026-12-19" + MD_SUFFIX)).exists()
