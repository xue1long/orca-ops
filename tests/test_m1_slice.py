import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from orca_ops.adapters.orca_cli import occurrence_kind_from_trigger, occurrence_status_from_run, project_run, project_automation
from orca_ops.adapters import orca_cli
from orca_ops.config import ConfigError, load_acceptance, load_metrics, load_plans
from orca_ops.cli import main
from orca_ops.ops.evaluator import MetricError, evaluate
from orca_ops.ops.reconciler import build_expected_occurrences
from orca_ops.ops.report import render
from orca_ops.ops.acceptance import evaluate_predicate
from orca_ops.storage import init_db, rows, upsert_metric_results, upsert_observations, upsert_occurrences
from orca_ops.storage import append_collection_attempts

ROOT = Path(__file__).parents[1]


@pytest.fixture(autouse=True)
def isolated_ledger_acl_fixture(monkeypatch):
    """M1 regression tests use isolated temp ledgers, never production ACLs."""
    import orca_ops.archive as archive_module
    monkeypatch.setattr(archive_module, "_validate_windows_acl", lambda _path, **_kwargs: None)


def _markdown_literal_violations(source):
    """Return Markdown path/string literals found anywhere in test source."""
    import ast

    tree = ast.parse(source)
    suffix = "." + "md"
    violations = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        value = node.value
        # Rule 4: fixture paths may be passed as test input, but tests must
        # make assertions about their structural handling rather than content.
        normalized = value.replace("\\", "/")
        fixture_path = normalized.startswith("tests/fixtures/") and normalized.endswith(suffix)
        if suffix in value and not fixture_path:
            violations.append((node.lineno, value))
    return violations


def plans():
    return [{"automation_id": "a1", "schedule_revision": 1, "timezone": "UTC",
             "rrule": "FREQ=HOURLY;BYMINUTE=0", "grace_minutes": 5,
             "acceptance_predicate_ref": "test:A01"}]


def test_a_normal_fire_and_b_missed_are_counted():
    occurrences = build_expected_occurrences(plans(), ("2026-12-19T09:00:00Z", "2026-12-19T11:00:00Z"),
        [{"id": "run1", "automationId": "a1", "scheduledFor": "2026-12-19T09:00:00Z", "startedAt": "2026-12-19T09:01:00Z", "trigger": "scheduled", "status": "completed"}], as_of="2026-12-19T12:00:00Z")
    assert [o["status"] for o in occurrences] == ["fired", "unknown"]
    result = evaluate("A01", occurrences, {"version": "1.0", "minimum_sample": 1}, window="2026-12-19 UTC", as_of="2026-12-19T12:00:00Z")
    assert (result["n"], result["d"], result["status"]) == (None, 2, "unknown")


def test_c_replay_is_idempotent():
    db = init_db(":memory:")
    item = build_expected_occurrences(plans(), ("2026-12-19T09:00:00Z", "2026-12-19T10:00:00Z"), as_of="2026-12-19T12:00:00Z")[0]
    upsert_occurrences(db, [item, item])
    assert len(rows(db, "expected_occurrences")) == 1
    assert evaluate("A01", rows(db, "expected_occurrences"), window="2026-12-19 UTC")["d"] == 1


def test_d_truncated_pagination_is_visible():
    db = init_db(":memory:")
    upsert_observations(db, [{"id": "a", "source_id": "a", "observed_at": "2026-12-19T00:00:00Z"}], truncated=True, pages_fetched=2)
    observation = rows(db, "observations")[0]
    assert observation["truncated"] == 1
    assert observation["pages_fetched"] == 2


def test_e_late_event_marks_occurrence_and_preserves_revision():
    p = plans()
    occurrence = build_expected_occurrences(p, ("2026-12-19T09:00:00Z", "2026-12-19T10:00:00Z"),
        [{"id": "late", "automationId": "a1", "scheduledFor": "2026-12-19T09:00:00Z", "startedAt": "2026-12-19T11:00:00Z", "trigger": "scheduled", "status": "completed"}], as_of="2026-12-19T12:00:00Z")[0]
    assert occurrence["late"] == 1
    old = evaluate("A01", [{**occurrence, "status": "missed"}], window="2026-12-19 UTC", as_of="2026-12-19T10:00:00Z")
    new = evaluate("A01", [occurrence], window="2026-12-19 UTC", as_of="2026-12-19T12:00:00Z")
    new["supersedes"] = old["result_id"]
    new["revision_reason"] = "late occurrence evidence arrived; recomputed affected window"
    db = init_db(":memory:")
    upsert_metric_results(db, [old, new])
    saved = rows(db, "metric_results")
    assert len(saved) == 2
    assert saved[1]["supersedes"] == old["result_id"]
    assert "late occurrence" in saved[1]["revision_reason"]


def test_f_zero_denominator_is_na_not_zero_or_hundred_percent():
    result = evaluate("A01", [], window="2026-12-19 UTC")
    assert result["status"] == "N/A"


def test_g_insufficient_baseline_is_explicit():
    result = evaluate("A01", [{"status": "fired", "evidence_ref": "run:x", "scheduled_at": "2026-12-19T00:00:00Z"}], {"version": "1.0", "minimum_sample": 3}, window="2026-12-19 UTC")
    assert result["status"] == "INSUFFICIENT_BASELINE"


def test_h_run_projection_drops_body_title_and_credentials_before_persistence():
    raw = json.loads((ROOT / "tests/fixtures/automation-run.json").read_text(encoding="utf-8"))
    projected = project_run(raw)
    serialized = json.dumps(projected)
    for secret in ("SENSITIVE_TITLE_SENTINEL", "SENSITIVE_BODY_SENTINEL", "SENSITIVE_MESSAGE_SENTINEL",
                   "SENSITIVE_PROMPT_SENTINEL", "PRIVATE_PROVIDER_SESSION_SENTINEL", "PRIVATE_ATTRIBUTION_SENTINEL",
                   "SENSITIVE_CONTEXT_SENTINEL", "SENSITIVE_PRECHECK_SENTINEL", "SENSITIVE_ERROR_SENTINEL"):
        assert secret not in serialized
    assert projected["trigger"] == "manual"
    assert projected["outputSnapshot"]["truncated"] is False
    assert "providerSessionIdHash" in projected and "attributionHash" in projected
    db = init_db(":memory:")
    projected.update(source_id="run:run-001", observed_at="2026-12-19T00:00:00Z")
    upsert_observations(db, [projected])
    dumped = json.dumps(rows(db, "observations"))
    assert "SENSITIVE_" not in dumped and "PRIVATE_" not in dumped


def test_i_report_has_fixed_top_row_and_metric_fields():
    result = evaluate("A01", [{"status": "fired", "evidence_ref": "orca-run:r1", "scheduled_at": "2026-12-19T00:00:00Z"}], window="2026-12-19 UTC", as_of="2026-12-19T12:00:00Z")
    report = render({"freshness": {"n": 1, "d": 1, "ratio": "100%", "last_success": "now", "coverage": "1/1", "quality": "fresh"}, "metrics": [result]})
    assert report.splitlines()[0].startswith("ops_run_freshness")
    for expected in ("Window:", "n/d:", "as_of:", "Definition version:", "orca-run:r1"):
        assert expected in report


def test_j_missing_plan_bad_toml_and_unknown_metric_fail():
    with pytest.raises(ConfigError):
        load_plans(ROOT / "config/not-present.toml")
    malformed = ROOT / "tests/fixtures/bad.toml"
    malformed.write_text("invalid = [", encoding="utf-8")
    try:
        with pytest.raises(ConfigError):
            load_metrics(malformed)
    finally:
        malformed.unlink(missing_ok=True)
    with pytest.raises(MetricError):
        evaluate("A02", [])
    with pytest.raises(ValueError):
        occurrence_kind_from_trigger("mystery")


def test_precheck_pass_and_skip_are_distinct_and_output_is_dropped():
    samples = json.loads((ROOT / "tests/fixtures/precheck-runs.json").read_text(encoding="utf-8"))
    projected = [project_run(item) for item in samples]
    assert occurrence_status_from_run(projected[0]["status"], projected[0]["precheckResult"]) == "fired"
    assert occurrence_status_from_run(projected[1]["status"], projected[1]["precheckResult"]) == "skipped_precheck"
    for item in projected:
        encoded = json.dumps(item)
        assert "stdout" not in encoded and "stderr" not in encoded and "command" not in encoded


def test_manual_run_is_extra_and_does_not_contaminate_scheduled_a01():
    manual = {"id": "manual-1", "runNumber": 1, "automationId": "a1", "scheduledFor": "2026-12-19T09:16:00Z",
              "startedAt": "2026-12-19T09:16:01Z", "status": "completed", "trigger": "manual"}
    occurrences = build_expected_occurrences(plans(), ("2026-12-19T09:00:00Z", "2026-12-19T10:00:00Z"), [manual], as_of="2026-12-19T12:00:00Z")
    assert len(occurrences) == 2
    assert occurrences[0]["status"] == "unknown"
    assert occurrences[1]["occurrence_kind"] == "manual" and occurrences[1]["planned"] is False
    result = evaluate("A01", occurrences, window="2026-12-19 UTC")
    assert (result["n"], result["d"]) == (None, 1)


def test_grace_pending_and_asia_shanghai_slots_are_utc():
    p = [{"automation_id": "daily", "schedule_revision": 1, "timezone": "Asia/Shanghai",
          "rrule": "FREQ=DAILY;BYHOUR=3;BYMINUTE=7", "grace_minutes": 5,
          "acceptance_predicate_ref": "test:A01"}]
    inside_grace = build_expected_occurrences(p, ("2026-12-18T00:00:00Z", "2026-12-19T00:00:00Z"), as_of="2026-12-18T19:09:00Z")
    assert len(inside_grace) == 1
    assert inside_grace[0]["scheduled_at"] == "2026-12-18T19:07:00+00:00"
    assert inside_grace[0]["status"] == "expected" and inside_grace[0]["pending"] is True


def test_f1_window_rejects_free_text_without_creating_database(tmp_path, capsys):
    db = tmp_path / "ledger.sqlite"
    assert main(["--db", str(db), "evaluate", "--window", "PRIVATE_WINDOW_SENTINEL"]) == 2
    assert not db.exists()
    assert "PRIVATE_WINDOW_SENTINEL" not in capsys.readouterr().err


def test_f2_f3_bad_timestamps_are_sanitized_and_fail_before_database(tmp_path, capsys):
    db = tmp_path / "ledger.sqlite"
    assert main(["--db", str(db), "reconcile", "--start", "BAD_START_SENTINEL", "--end", "2026-12-19T00:00:00Z"]) == 2
    message = capsys.readouterr().err
    assert "BAD_START_SENTINEL" not in message and "valid ISO time" in message
    assert not db.exists()
    assert main(["--db", str(db), "reconcile", "--start", "2026-12-19T00:00:00Z", "--end", "PRIVATE_END_SENTINEL"]) == 2
    assert "PRIVATE_END_SENTINEL" not in capsys.readouterr().err
    assert not db.exists()


def test_f4_unknown_trigger_is_scrubbed_and_error_does_not_echo():
    sentinel = "x" * 80 + "☃PRIVATE_TRIGGER_SENTINEL"
    projected = project_run({"id": "r", "trigger": sentinel})
    serialized = json.dumps(projected)
    assert projected["trigger"] == "unknown"
    assert "trigger_summary" not in projected
    assert "triggerSummaryHash" in projected
    assert sentinel not in serialized and "PRIVATE_TRIGGER_SENTINEL" not in serialized
    with pytest.raises(ValueError) as exc:
        occurrence_kind_from_trigger(sentinel)
    assert sentinel not in str(exc.value)


def test_g1_completeness_is_selected_per_slot_and_reports_basis():
    window = ("2026-12-19T09:00:00Z", "2026-12-19T11:00:00Z")
    evidence = [
        {"automation_id": "a1", "observed_at": "2026-12-19T09:06:00Z", "truncated": False},
        {"automation_id": "a1", "observed_at": "2026-12-19T10:06:00Z", "truncated": True},
    ]
    result = build_expected_occurrences(plans(), window, as_of="2026-12-19T12:00:00Z", collection_observations=evidence)
    from orca_ops.cli import _project_report_model
    completeness_model = _project_report_model({"completeness_evidence": result})["completeness_evidence"]
    assert [(item["status"], item["completeness_observed_at"], item["completeness_truncated"]) for item in completeness_model] == [
        ("missed", "2026-12-19T09:06:00Z", 0), ("unknown", "2026-12-19T10:06:00Z", 1)]
    mixed = build_expected_occurrences([plans()[0]], window, as_of="2026-12-19T12:00:00Z", collection_observations=[
        {"automation_id": "a1", "observed_at": "2026-12-19T09:06:00Z", "truncated": False},
        {"automation_id": "a1", "observed_at": "2026-12-19T10:06:00Z", "truncated": True}])
    assert {item["automation_id"] for item in mixed} == {"a1"}
    assert [item["status"] for item in mixed] == ["missed", "unknown"]
    assert "Slot completeness evidence" in render({"completeness_evidence": completeness_model})
    no_evidence = build_expected_occurrences(plans(), window[:1] + ("2026-12-19T10:00:00Z",), as_of="2026-12-19T12:00:00Z", collection_observations=[])
    assert no_evidence[0]["status"] == "unknown" and no_evidence[0]["completeness_observed_at"] is None


def test_g2_corrupt_observation_is_counted_and_slot_is_unknown(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    db.execute("INSERT INTO observations VALUES(?,?,?,?,?,?)", ("corrupt", plans()[0]["automation_id"], "2020-01-01T12:00:00Z", "{broken", 0, 1))
    db.commit()
    db.close()
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text(f'''[[plan]]\nautomation_id = "{plans()[0]["automation_id"]}"\nschedule_revision = 1\ntimezone = "UTC"\nrrule = "FREQ=HOURLY;BYMINUTE=0"\ngrace_minutes = 5\nacceptance_predicate_ref = "test"\n''', encoding="utf-8")
    config_dir.joinpath("metrics.toml").write_text('[metrics.A01]\nformula="f"\nversion="1"\nwindow="w"\nmissing_rule="unknown"\n', encoding="utf-8")
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "reconcile", "--start", "2020-01-01T11:00:00Z", "--end", "2020-01-01T12:00:00Z", "--json"]) == 0
    output = capsys.readouterr().out
    assert json.loads(output)["occurrences_upserted"] >= 1
    db = init_db(db_path)
    assert rows(db, "expected_occurrences")[0]["status"] == "unknown"
    db.close()
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "doctor", "--json"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["coverage"]["observation_parse_failures"] == 1
    assert plans()[0]["automation_id"] in doctor["coverage"]["parse_failure_automation_ids"]
    assert main(["--db", str(db_path), "report", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["model"]["collection"]["observation_parse_failures"] == 1
    assert report["model"]["collection"]["parse_failure_automation_ids"] == [plans()[0]["automation_id"]]


def test_g3_unknown_trigger_persists_only_hash():
    original = "Password123 SECRETKEY"
    projected = project_run({"id": "r", "trigger": original})
    serialized = json.dumps(projected)
    assert original not in serialized and "Password123 SECRETKEY" not in serialized
    assert "triggerSummaryHash" in projected and "trigger_summary" not in projected


def test_g4_bad_recurrence_and_config_errors_do_not_echo_free_text(tmp_path, capsys):
    secret = "PRIVATE_RRULE_SENTINEL"
    with pytest.raises(ValueError) as exc:
        build_expected_occurrences([{**plans()[0], "rrule": secret}], ("2026-12-19T09:00:00Z", "2026-12-19T10:00:00Z"))
    assert secret not in str(exc.value)
    bad_config = tmp_path / "secret-config.toml"
    bad_config.write_text(f'bad = "{secret}\n', encoding="utf-8")
    with pytest.raises(ConfigError) as config_exc:
        load_plans(bad_config)
    assert secret not in str(config_exc.value) and str(tmp_path) not in str(config_exc.value)
    config_dir = tmp_path / "cli-config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text(f'''[[plan]]\nautomation_id = "a1"\nschedule_revision = 1\ntimezone = "UTC"\nrrule = "{secret}"\ngrace_minutes = 5\nacceptance_predicate_ref = "test"\n''', encoding="utf-8")
    assert main(["--config-dir", str(config_dir), "--db", str(tmp_path / "ledger.sqlite"), "reconcile", "--start", "2026-12-19T09:00:00Z", "--end", "2026-12-19T10:00:00Z"]) == 2
    assert secret not in capsys.readouterr().err


@pytest.mark.parametrize(("field", "value"), [("timezone", "PRIVATE_TIMEZONE_SENTINEL"), ("rrule", "PRIVATE_RRULE_SENTINEL")])
def test_h2_bad_plan_config_fails_before_ledger_and_sanitizes_output(tmp_path, capsys, field, value):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    plan = plans()[0]
    config_dir.joinpath("plans.toml").write_text(
        f'''[[plan]]\nautomation_id = "a1"\nschedule_revision = 1\ntimezone = "{value if field == 'timezone' else 'UTC'}"\nrrule = "{value if field == 'rrule' else 'FREQ=HOURLY;BYMINUTE=0'}"\ngrace_minutes = 5\nacceptance_predicate_ref = "test"\n''', encoding="utf-8")
    db = tmp_path / "ledger.sqlite"
    assert main(["--config-dir", str(config_dir), "--db", str(db), "reconcile", "--start", "2026-12-19T09:00:00Z", "--end", "2026-12-19T10:00:00Z"]) != 0
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "Traceback" not in output and value not in output and str(tmp_path) not in output
    assert not db.exists()


@pytest.mark.parametrize(("field", "bad_value", "sentinel"), [
    ("grace_minutes", '"PRIVATE_GRACE_TYPE"', "PRIVATE_GRACE_TYPE"), ("grace_minutes", '"nope"', "nope"), ("grace_minutes", "-1", "-1"),
    ("grace_minutes", "10081", "10081"), ("schedule_revision", '"PRIVATE REVISION"', "PRIVATE REVISION"),
    ("schedule_revision", "0", "0"), ("schedule_revision", "true", "true"),
    ("automation_id", '"PRIVATE AUTOMATION"', "PRIVATE AUTOMATION"),
    ("automation_id", "false", "false"),
    ("acceptance_predicate_ref", '"PRIVATE PREDICATE"', "PRIVATE PREDICATE"),
    ("timezone", '"PRIVATE_TIMEZONE"', "PRIVATE_TIMEZONE"), ("rrule", '"FREQ=HOURLY;BYMINUTE=999"', "FREQ=HOURLY;BYMINUTE=999"),
    ("rrule", '"FREQ=HOURLY;BYMINUTE=0;BYMINUTE=1"', "FREQ=HOURLY;BYMINUTE=0;BYMINUTE=1"),
    ("rrule", '"FREQ=DAILY;BYHOUR=24"', "FREQ=DAILY;BYHOUR=24"), ("rrule", '"FREQ=HOURLY;BYSECOND=1"', "FREQ=HOURLY;BYSECOND=1"),
    ("workspace_mode", '"PRIVATE_MODE"', "PRIVATE_MODE"), ("precheck", '"../PRIVATE_COMMAND"', "../PRIVATE_COMMAND"),
])
def test_h2_every_plan_field_is_validated_before_ledger(tmp_path, capsys, field, bad_value, sentinel):
    values = {"automation_id": '"a1"', "schedule_revision": "1", "timezone": '"UTC"',
              "rrule": '"FREQ=HOURLY;BYMINUTE=0"', "grace_minutes": "5",
              "acceptance_predicate_ref": '"test"'}
    values[field] = bad_value
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text("[[plan]]\n" + "\n".join(f"{k} = {v}" for k, v in values.items()), encoding="utf-8")
    db = tmp_path / "ledger.sqlite"
    code = main(["--config-dir", str(config_dir), "--db", str(db), "reconcile", "--start", "2026-12-19T09:00:00Z", "--end", "2026-12-19T10:00:00Z"])
    captured = capsys.readouterr()
    assert code != 0 and "Traceback" not in captured.out + captured.err
    assert sentinel not in captured.out and sentinel not in captured.err
    assert not db.exists()


def test_h2_stderr_echo_guard_rejects_a_mutated_echoing_error():
    injected = "PRIVATE_INJECTED_VALUE"
    captured = type("Captured", (), {"out": "", "err": f"invalid value {injected}"})()
    # A mutated error that echoes an injected value must be caught by this exact assertion.
    with pytest.raises(AssertionError):
        assert injected not in captured.out and injected not in captured.err


@pytest.mark.parametrize(("field", "bad_value", "sentinel"), [
    ("formula", '"' + "x" * 2050 + '"', "x" * 32),
    ("version", '"BAD\\u000aVERSION"', "BAD"),
    ("definition", "42", "42"), ("source_fields", '"not-a-list"', "not-a-list"),
    ("evidence_index", '"' + "E" * 2050 + '"', "E" * 32),
    ("inclusion_rule", '"bad\\u0001text"', "bad"),
    ("window", '"bad\\u0000text"', "bad"),
    ("timezone", '"' + "T" * 2050 + '"', "T" * 32),
    ("threshold", "42", "42"), ("owner", '"OWNER\\u0001BAD"', "OWNER"),
])
def test_j3_metrics_free_text_validation_precedes_ledger(tmp_path, capsys, field, bad_value, sentinel):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("metrics.toml").write_text(
        '[metrics.A01]\nformula="f"\nversion="1"\nwindow="w"\nmissing_rule="unknown"\n' +
        f"{field}={bad_value}\n", encoding="utf-8")
    db = tmp_path / "ledger.sqlite"
    assert main(["--config-dir", str(config_dir), "--db", str(db), "evaluate", "--window", "2026-12-19 UTC"]) != 0
    captured = capsys.readouterr()
    assert sentinel not in captured.out and sentinel not in captured.err
    assert "Traceback" not in captured.out + captured.err
    assert not db.exists()


@pytest.mark.parametrize("field", ["threshold", "owner", "definition", "source_fields", "evidence_index", "inclusion_rule", "window", "timezone"])
@pytest.mark.parametrize("kind", ["overlong", "control", "type"])
def test_j3_each_reportable_metric_field_rejects_unsafe_shape(tmp_path, capsys, field, kind):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    if field == "source_fields":
        invalid = {"overlong": '["' + "x" * 300 + '"]', "control": '["bad\\u0001text"]', "type": '"not-list"'}[kind]
        sentinel = {"overlong": "x" * 32, "control": "bad", "type": "not-list"}[kind]
    else:
        invalid = {"overlong": '"' + "x" * 2050 + '"', "control": '"bad\\u0001text"', "type": "42"}[kind]
        sentinel = {"overlong": "x" * 32, "control": "bad", "type": "42"}[kind]
    config_dir.joinpath("metrics.toml").write_text(
        '[metrics.A01]\nformula="f"\nversion="1"\nwindow="w"\nmissing_rule="unknown"\n' +
        f"{field}={invalid}\n", encoding="utf-8")
    db = tmp_path / "ledger.sqlite"
    assert main(["--config-dir", str(config_dir), "--db", str(db), "evaluate", "--window", "2026-12-19 UTC"]) != 0
    captured = capsys.readouterr()
    assert sentinel not in captured.out and sentinel not in captured.err
    assert "Traceback" not in captured.out + captured.err
    assert not db.exists()


def test_j2_j4_list_failure_is_recorded_and_old_evidence_remains_valid(tmp_path, capsys, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text(
        '[[plan]]\nautomation_id="a1"\nschedule_revision=1\ntimezone="UTC"\nrrule="FREQ=HOURLY;BYMINUTE=0"\n' +
        'grace_minutes=5\nacceptance_predicate_ref="test"\n[[plan]]\nautomation_id="a2"\n' +
        'schedule_revision=1\ntimezone="UTC"\nrrule="FREQ=HOURLY;BYMINUTE=0"\ngrace_minutes=5\nacceptance_predicate_ref="test"\n',
        encoding="utf-8")
    config_dir.joinpath("metrics.toml").write_text('[metrics.A01]\nformula="f"\nversion="1"\nwindow="w"\nmissing_rule="unknown"\n', encoding="utf-8")
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    upsert_observations(db, [{"id": "a1", "automationId": "a1", "source_id": "old-a1", "observed_at": "2020-01-01T09:06:00Z"}], truncated=False)
    db.close()
    monkeypatch.setattr("orca_ops.cli.collect_automations", lambda: (_ for _ in ()).throw(RuntimeError("failed")))
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "collect", "--json"]) == 2
    collect = json.loads(capsys.readouterr().out)
    assert collect["collection_failures"] == 2 and collect["collection_failure_automation_ids"] == ["a1", "a2"]
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "reconcile", "--start", "2020-01-01T09:00:00Z", "--end", "2020-01-01T10:00:00Z", "--json"]) == 0
    capsys.readouterr()
    db = init_db(db_path)
    by_id = {item["automation_id"]: item["status"] for item in rows(db, "expected_occurrences")}
    assert by_id == {"a1": "missed", "a2": "unknown"}
    failures = [item for item in rows(db, "collection_attempts") if item["failed"]]
    assert len(failures) == 2
    db.close()
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "doctor", "--json"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["coverage"]["collection_failures"] == 2
    assert doctor["coverage"]["collection_failure_automation_ids"] == ["a1", "a2"]
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "report", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["model"]["collection"]["collection_failures"] == 2
    assert "Collection failures: 2" in report["markdown"]


def test_j2_invalid_config_does_not_create_ledger(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text("invalid = true\n", encoding="utf-8")
    db = tmp_path / "ledger.sqlite"
    monkeypatch.setattr("orca_ops.cli.collect_automations", lambda: (_ for _ in ()).throw(RuntimeError("unused")))
    assert main(["--config-dir", str(config_dir), "--db", str(db), "collect"]) != 0
    assert not db.exists()


@pytest.mark.parametrize("sample", ["inf", "nan"])
def test_minimum_sample_rejects_non_finite_without_echo_or_ledger(tmp_path, capsys, sample):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("metrics.toml").write_text(
        '[metrics.A01]\nformula="f"\nversion="1"\nwindow="w"\nmissing_rule="unknown"\n' +
        f"minimum_sample={sample}\n", encoding="utf-8")
    db = tmp_path / "ledger.sqlite"
    assert main(["--config-dir", str(config_dir), "--db", str(db), "evaluate", "--window", "2026-12-19 UTC"]) != 0
    output = capsys.readouterr()
    assert "finite number" in output.out + output.err
    assert sample not in output.out + output.err
    assert not db.exists()


def test_runs_failure_appends_attempt_without_erasing_complete_evidence(tmp_path, capsys, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text(
        '[[plan]]\nautomation_id="a1"\nschedule_revision=1\ntimezone="UTC"\n' +
        'rrule="FREQ=HOURLY;BYMINUTE=0"\ngrace_minutes=5\nacceptance_predicate_ref="test"\n',
        encoding="utf-8")
    config_dir.joinpath("metrics.toml").write_text('[metrics.A01]\nformula="f"\nversion="1"\nwindow="w"\nmissing_rule="unknown"\n', encoding="utf-8")
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    append_collection_attempts(db, [{"attempt_id": "complete-1", "automation_id": "a1", "observed_at": "2020-01-01T09:06:00Z", "complete": True, "truncated": False, "failed": False}])
    upsert_observations(db, [{"id": "run-1", "automationId": "a1", "source_id": "run:run-1", "observed_at": "2020-01-01T09:06:00Z", "runNumber": 1}])
    db.close()
    monkeypatch.setattr("orca_ops.cli.collect_automations", lambda: [{"id": "a1", "automationId": "a1"}])
    monkeypatch.setattr("orca_ops.cli.collect_runs", lambda _aid: (_ for _ in ()).throw(RuntimeError("failed")))
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "collect", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["collection_failures"] == 1
    db = init_db(db_path)
    attempt_rows = rows(db, "collection_attempts")
    assert len(attempt_rows) == 2
    assert any(item["complete"] == 1 and item["failed"] == 0 and item["observed_at"] == "2020-01-01T09:06:00Z" for item in attempt_rows)
    assert any(item["failed"] == 1 and item["truncated"] == 1 for item in attempt_rows)
    assert rows(db, "observations")[0]["source_id"] == "run:run-1"
    db.close()
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "reconcile", "--start", "2020-01-01T09:00:00Z", "--end", "2020-01-01T10:00:00Z", "--json"]) == 0
    capsys.readouterr()
    db = init_db(db_path)
    occurrence = rows(db, "expected_occurrences")[0]
    assert occurrence["status"] == "missed"
    assert occurrence["completeness_observed_at"] == "2020-01-01T09:06:00Z"
    db.close()
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "doctor", "--json"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["coverage"]["collection_failures"] == 1
    assert doctor["coverage"]["collection_failure_automation_ids"] == ["a1"]
    assert doctor["coverage"]["latest_attempts"][0]["failed"] is True
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "report", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["model"]["collection"]["collection_failures"] == 1
    assert report["model"]["collection"]["collection_failure_automation_ids"] == ["a1"]
    assert report["model"]["collection"]["latest_attempts"][0]["failed"] is True


def test_recollecting_same_run_is_idempotent(tmp_path):
    db = init_db(tmp_path / "ledger.sqlite")
    item = {"id": "r1", "automationId": "a1", "source_id": "run:r1", "observed_at": "2026-12-19T10:00:00Z", "runNumber": 1}
    upsert_observations(db, [item])
    upsert_observations(db, [{**item, "observed_at": "2026-12-19T11:00:00Z"}])
    stored = rows(db, "observations")
    assert len(stored) == 1 and stored[0]["source_id"] == "run:r1"


def test_h2_root_version_is_validated_before_ledger(tmp_path, capsys):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text('version="PRIVATE_VERSION"\n' + "\n".join([
        "[[plan]]", 'automation_id="a1"', "schedule_revision=1", 'timezone="UTC"',
        'rrule="FREQ=HOURLY"', "grace_minutes=0", 'acceptance_predicate_ref="test"', ""]), encoding="utf-8")
    db = tmp_path / "ledger.sqlite"
    assert main(["--config-dir", str(config_dir), "--db", str(db), "reconcile", "--start", "2026-12-19T09:00:00Z", "--end", "2026-12-19T10:00:00Z"]) != 0
    captured = capsys.readouterr()
    assert "PRIVATE_VERSION" not in captured.out + captured.err and "Traceback" not in captured.err
    assert not db.exists()


def test_h1_default_evidence_is_unknown_and_slot_evidence_is_unchanged():
    window = ("2026-12-19T09:00:00Z", "2026-12-19T10:00:00Z")
    default = build_expected_occurrences(plans(), window, as_of="2026-12-19T12:00:00Z")
    evidenced = build_expected_occurrences(plans(), window, as_of="2026-12-19T12:00:00Z", collection_observations=[{"automation_id": "a1", "observed_at": "2026-12-19T09:06:00Z", "truncated": False}])
    assert default[0]["status"] == "unknown"
    assert evidenced[0]["status"] == "missed" and evidenced[0]["completeness_observed_at"] == "2026-12-19T09:06:00Z"


def test_g5_duplicate_idless_runs_are_deduplicated(monkeypatch):
    def fake(_args):
        return 0, {"runs": [{"trigger": "manual", "status": "completed"}, {"trigger": "manual", "status": "completed"}]}
    monkeypatch.setattr(orca_cli, "run_orca_json", fake)
    collected = orca_cli.collect_runs("a1")
    assert len(collected) == 1


def test_g6_database_truncated_column_is_authoritative(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    item = {"id": "a1", "automationId": plans()[0]["automation_id"], "source_id": "a1", "observed_at": "2020-01-01T12:00:00Z"}
    upsert_observations(db, [item], truncated=True)
    stored = rows(db, "observations")[0]
    assert "collection_truncated" not in json.loads(stored["payload_json"])
    assert stored["truncated"] == 1
    db.close()
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text(f'''[[plan]]\nautomation_id = "{plans()[0]["automation_id"]}"\nschedule_revision = 1\ntimezone = "UTC"\nrrule = "FREQ=HOURLY;BYMINUTE=0"\ngrace_minutes = 5\nacceptance_predicate_ref = "test"\n''', encoding="utf-8")
    assert main(["--config-dir", str(config_dir), "--db", str(db_path), "reconcile", "--start", "2020-01-01T11:00:00Z", "--end", "2020-01-01T12:00:00Z"]) == 0
    capsys.readouterr()
    db = init_db(db_path)
    result = rows(db, "expected_occurrences")[0]
    assert result["status"] == "unknown" and result["completeness_truncated"] == 1
    db.close()


def test_f5_run_pages_follow_cursors_deduplicate_and_report_truncation(monkeypatch):
    answers = iter([
        {"runs": [{"id": "r1", "trigger": "scheduled"}], "nextCursor": "cursor-2"},
        {"runs": [{"id": "r1", "trigger": "scheduled"}, {"id": "r2", "trigger": "manual"}], "truncated": True},
    ])
    calls = []
    def fake(args):
        calls.append(args)
        return 0, next(answers)
    monkeypatch.setattr(orca_cli, "run_orca_json", fake)
    collected = orca_cli.collect_runs("a1")
    assert len(calls) == 2 and "--cursor" in calls[1] and calls[1][-1] == "cursor-2"
    assert [item["id"] for item in collected] == ["r1", "r2"]
    assert all(item["pages_fetched"] == 2 and item["collection_truncated"] for item in collected)


def test_f6_metric_definition_has_window_sources_inclusion_threshold_and_owner():
    definition = load_metrics(ROOT / "config/metrics.toml")["A01"]
    assert all(key in definition for key in ("definition", "source_fields", "evidence_index", "timezone", "inclusion_rule", "threshold", "owner"))
    assert "grace_until" in definition["inclusion_rule"] and "待指定" in definition["owner"]


def test_slice2_a02_inclusion_rule_stands_alone_on_missing_start_evidence():
    inclusion_rule = load_metrics(ROOT / "config/metrics.toml")["A02"]["inclusion_rule"]
    assert "status=fired" in inclusion_rule
    assert "remain in the denominator" in inclusion_rule
    assert "startedAt" in inclusion_rule and "dispatchedAt" in inclusion_rule and "launchedAt" in inclusion_rule


def test_f7_f8_pending_exclusions_are_separate_and_denominator_evidence_is_kept():
    items = [
        {"occurrence_key": "due", "scheduled_at": "2026-12-19T00:00:00Z", "status": "missed", "planned": 1, "pending": 0, "occurrence_kind": "scheduled", "evidence_ref": "slot:due"},
        {"occurrence_key": "grace", "scheduled_at": "2026-12-19T01:00:00Z", "status": "expected", "planned": 1, "pending": 1},
        {"occurrence_key": "unk", "scheduled_at": "2026-12-19T02:00:00Z", "status": "unknown", "planned": 1, "pending": 0, "occurrence_kind": "scheduled", "evidence_ref": "slot:unk"},
    ]
    result = evaluate("A01", items, window="2026-12-19 UTC")
    assert result["d"] == 2 and result["unknown_count"] == 1
    assert result["exclusion_count"] == 1 and result["exclusions"][0]["reason"] == "pending_or_in_grace"
    assert result["evidence_refs"] == ["occurrence:due", "occurrence:unk", "slot:due", "slot:unk"]
    from orca_ops.cli import _project_report_model
    metric_model = _project_report_model({"metrics": [result]})["metrics"][0]
    assert metric_model["exclusion_count"] == 1
    assert metric_model["exclusions"][0]["reason"] == "pending_or_in_grace"
    assert metric_model["exclusions"][0]["count"] == 1 and metric_model["exclusions"][0]["occurrence_refs"] == ["grace"]


def test_f9_usage_provider_ids_are_hashed():
    projected = project_run({"id": "r", "usage": {"providerSessionId": "PRIVATE_USAGE_SESSION", "attribution": "PRIVATE_USAGE_ATTR"}})
    encoded = json.dumps(projected)
    assert "PRIVATE_USAGE" not in encoded
    assert "providerSessionIdHash" in projected["usage"] and "attributionHash" in projected["usage"]


def test_f10_report_model_is_structural_and_markdown_subset_is_clear():
    model = {"as_of": "2026-12-19", "freshness": {"n": 1}, "metrics": [], "occurrence_summary": [], "additional_runs": []}
    from orca_ops.cli import _project_report_model
    projected = _project_report_model({**model, "body": "PRIVATE_BODY_SENTINEL", "unknown": "PRIVATE_UNKNOWN_SENTINEL"})
    assert set(projected) == {"as_of", "freshness", "metrics", "occurrence_summary", "additional_runs"}
    assert "PRIVATE_BODY_SENTINEL" not in json.dumps(projected)
    assert "PRIVATE_UNKNOWN_SENTINEL" not in json.dumps(projected)
    assert "as_of" in projected and projected["as_of"] == model["as_of"]


def test_f11_bytecode_cache_is_ignored():
    import subprocess
    assert subprocess.run(["git", "check-ignore", "tests/__pycache__/test_m1_slice.pyc"], cwd=ROOT, capture_output=True).returncode == 0


def test_doctor_is_read_only_and_does_not_create_ledger(tmp_path):
    db = tmp_path / "missing-ledger.sqlite"
    assert main(["--db", str(db), "doctor", "--json"]) == 0
    assert not db.exists()


def test_f12_evaluator_filters_business_day_and_excludes_outside_sentinel():
    items = [
        {"occurrence_key": "a", "scheduled_at": "2026-12-18T16:30:00Z", "status": "fired", "planned": 1, "pending": 0, "occurrence_kind": "scheduled", "evidence_ref": "run:in"},
        {"occurrence_key": "b", "scheduled_at": "2026-12-19T16:30:00Z", "status": "missed", "planned": 1, "pending": 0, "occurrence_kind": "scheduled", "evidence_ref": "run:other-day"},
        {"occurrence_key": "outside-sentinel", "scheduled_at": "2026-12-17T16:30:00Z", "status": "fired", "planned": 1, "pending": 0, "occurrence_kind": "scheduled", "evidence_ref": "PRIVATE_OUTSIDE_SENTINEL"},
    ]
    day1 = evaluate("A01", items, window="2026-12-19 Asia/Shanghai")
    day2 = evaluate("A01", items, window="2026-12-20 Asia/Shanghai")
    empty = evaluate("A01", items, window="2026-12-21 Asia/Shanghai")
    assert (day1["n"], day1["d"]) == (1, 1) and (day2["n"], day2["d"]) == (0, 1)
    assert empty["d"] == 0 and empty["status"] == "N/A"
    assert "PRIVATE_OUTSIDE_SENTINEL" not in json.dumps([day1, day2, empty])


def test_f13_truncated_collection_gap_is_unknown_complete_gap_is_missed():
    window = ("2026-12-19T09:00:00Z", "2026-12-19T10:00:00Z")
    partial = build_expected_occurrences(plans(), window, as_of="2026-12-19T12:00:00Z")
    complete = build_expected_occurrences(plans(), window, as_of="2026-12-19T12:00:00Z", collection_observations=[{"automation_id": "a1", "observed_at": "2026-12-19T09:06:00Z", "truncated": False}])
    assert partial[0]["status"] == "unknown"
    assert complete[0]["status"] == "missed"
    from orca_ops.cli import _project_report_model
    model = _project_report_model({"collection": {"pages_fetched": 2, "truncated": True}})
    assert model["collection"] == {"pages_fetched": 2, "truncated": True}


def test_f13_cli_passes_truncated_observation_state_into_reconciliation(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    upsert_observations(db, [{"id": "a1", "source_id": "a1", "automationId": plans()[0]["automation_id"],
                              "observed_at": "2020-01-01T12:00:00Z", "collection_truncated": True,
                              "pages_fetched": 2}], truncated=True, pages_fetched=2)
    db.close()
    assert main(["--db", str(db_path), "reconcile", "--start", "2020-01-01T09:00:00Z", "--end", "2020-01-01T10:00:00Z"]) == 0
    db = init_db(db_path)
    reconciled = rows(db, "expected_occurrences")
    assert reconciled and reconciled[0]["status"] == "unknown"
    db.close()


def test_slice2_a02_counts_only_fired_and_requires_start_evidence():
    rows_ = [
        {"status": "fired", "scheduled_at": "2026-12-19T01:00:00Z", "startedAt": "2026-12-19T01:01:00Z"},
        {"status": "fired", "scheduled_at": "2026-12-19T02:00:00Z"},
        {"status": "skipped_precheck", "scheduled_at": "2026-12-19T03:00:00Z"},
        {"status": "missed", "scheduled_at": "2026-12-19T04:00:00Z"},
    ]
    got = evaluate("A02", rows_, {"version": "1.0"}, window="2026-12-19 UTC")
    assert (got["n"], got["d"]) == (1, 2)


def test_slice2_a04_predicate_stays_metadata_only_and_emits_explicit_missing():
    pred = load_acceptance(ROOT / "config/acceptance.toml")[0]
    good = evaluate_predicate(pred, {"status": "completed", "outputSnapshot": {"truncated": False, "dayDataRead": True, "deliveryComplete": True}, "error": None}, ["run:r1"])
    assert good["verdict"] == "PASS"
    missing = evaluate_predicate(pred, {"status": "completed", "body": "PRIVATE_BODY"})
    assert missing["verdict"] == "NOT_RUN"
    assert missing["checks"][1]["result"] == "NOT_RUN"
    assert "PRIVATE_BODY" not in json.dumps(missing)
    scored = evaluate("A04", [
        {"status": "fired", "scheduled_at": "2026-12-19T01:00:00Z", "verdict": "PASS"},
        {"status": "fired", "scheduled_at": "2026-12-19T02:00:00Z", "verdict": "NOT_RUN"},
        {"status": "expected", "scheduled_at": "2026-12-19T03:00:00Z", "pending": 1, "verdict": "PASS"},
    ], {"version": "1.0"}, window="2026-12-19 UTC")
    assert (scored["n"], scored["d"], scored["not_run_count"]) == (1, 2, 1)
    blocked = evaluate_predicate({**pred, "on_missing_field": "BLOCKED"}, {"status": "completed"})
    assert blocked["verdict"] == "BLOCKED" and blocked["checks"][1]["result"] == "BLOCKED"


@pytest.mark.parametrize(("day_read", "delivery_complete", "expected"), [
    (True, True, "PASS"),
    (False, True, "FAIL"),
    (True, False, "FAIL"),
    (None, True, "NOT_RUN"),
    (True, None, "NOT_RUN"),
    (1, True, "NOT_RUN"),
    (True, 1, "NOT_RUN"),
    ("true", True, "NOT_RUN"),
    (True, "true", "NOT_RUN"),
    ("omit", True, "NOT_RUN"),
    (True, "omit", "NOT_RUN"),
])
def test_t02_delivery_evidence_is_ledger_backed_and_visible_in_cli_report(tmp_path, capsys, day_read, delivery_complete, expected):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    occurrence = {
        "occurrence_key": "t02-occurrence", "automation_id": "a87c384f-8137-4c31-bac7-71e76963b2de",
        "schedule_revision": "1", "scheduled_at": "2026-12-19T09:00:00Z",
        "due_at": "2026-12-19T09:05:00Z", "timezone": "UTC", "occurrence_kind": "scheduled",
        "status": "fired", "occurred_at": "2026-12-19T09:01:00Z", "evidence_ref": "run:t02-run",
        "late": 0, "grace_until": "2026-12-19T09:05:00Z", "pending": 0, "planned": 1,
    }
    upsert_occurrences(db, [occurrence])
    snapshot = {"truncated": False, "dayDataRead": day_read, "deliveryComplete": delivery_complete}
    if day_read == "omit":
        snapshot.pop("dayDataRead")
    if delivery_complete == "omit":
        snapshot.pop("deliveryComplete")
    upsert_observations(db, [{"id": "t02-run", "source_id": "run:t02-run", "automationId": occurrence["automation_id"],
                             "observed_at": "2026-12-19T09:01:00Z", "status": "completed", "error": None,
                             "outputSnapshot": snapshot}])
    db.close()

    assert main(["--config-dir", str(ROOT / "config"), "--db", str(db_path), "evaluate", "--metric", "A04",
                 "--window", "2026-12-19 UTC", "--json"]) == 0
    evaluated = json.loads(capsys.readouterr().out)
    assert evaluated["checks"]
    delivery_checks = {check["check_id"]: check["result"] for check in evaluated["checks"]}
    assert delivery_checks["day-data-read"] == ("NOT_RUN" if day_read == "omit" or type(day_read) is not bool else "PASS" if day_read else "FAIL")
    assert delivery_checks["delivery-complete"] == ("NOT_RUN" if delivery_complete == "omit" or type(delivery_complete) is not bool else "PASS" if delivery_complete else "FAIL")
    assert (evaluated["n"], evaluated["d"]) == (int(expected == "PASS"), 1)

    assert main(["--config-dir", str(ROOT / "config"), "--db", str(db_path), "report", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["model"]
    report_checks = {check["check_id"]: check["result"] for metric in report["metrics"] for check in metric.get("checks", [])}
    assert report_checks == delivery_checks | {"status-completed": "PASS", "snapshot-complete": "PASS", "no-error": "PASS"}


def test_t02_raw_fixture_does_not_yet_supply_delivery_evidence():
    raw = json.loads((ROOT / "tests/fixtures/automation-run.json").read_text(encoding="utf-8"))
    projected = project_run(raw)
    assert "dayDataRead" not in raw.get("outputSnapshot", {})
    assert "deliveryComplete" not in raw.get("outputSnapshot", {})
    assert "dayDataRead" not in projected.get("outputSnapshot", {})
    assert "deliveryComplete" not in projected.get("outputSnapshot", {})


@pytest.mark.parametrize(("content", "expected"), [
    ('{"dayDataRead":false,"deliveryComplete":false}', (False, False)),
    (' { "dayDataRead" : true, "deliveryComplete" : true } ', (True, True)),
    ('{"dayDataRead":true,"deliveryComplete":true,"extra":false}', None),
    ('prefix {"dayDataRead":true,"deliveryComplete":true}', None),
    ('{"dayDataRead":true,"deliveryComplete":true} suffix', None),
    ('{"dayDataRead":null,"deliveryComplete":true}', None),
    ('{"dayDataRead":1,"deliveryComplete":true}', None),
    ('{"dayDataRead":"true","deliveryComplete":true}', None),
    ('PILOT-OK', None),
    ('{"dayDataRead":true,"dayDataRead":false,"deliveryComplete":true}', None),
])
def test_t02_json_content_bridge_requires_exact_boolean_object(content, expected):
    projected = project_run({"id": "bridge", "outputSnapshot": {"content": content}})
    snapshot = projected["outputSnapshot"]
    predicate = load_acceptance(ROOT / "config/acceptance.toml")[0]
    result = evaluate_predicate(predicate, projected)
    if expected is None:
        assert "dayDataRead" not in snapshot
        assert "deliveryComplete" not in snapshot
        assert result["verdict"] == "NOT_RUN"
        assert {check["result"] for check in result["checks"]
                if check["check_id"] in {"day-data-read", "delivery-complete"}} == {"NOT_RUN"}
    else:
        assert (snapshot["dayDataRead"], snapshot["deliveryComplete"]) == expected
        assert all(type(snapshot[key]) is bool for key in ("dayDataRead", "deliveryComplete"))
        delivery_results = {check["check_id"]: check["result"] for check in result["checks"]
                            if check["check_id"] in {"day-data-read", "delivery-complete"}}
        wanted = "PASS" if expected == (True, True) else "FAIL"
        assert set(delivery_results.values()) == {wanted}
    assert "content" not in snapshot


def test_t02_json_content_bridge_persists_only_booleans_and_report_metadata(tmp_path, capsys):
    raw = {"id": "bridge-run", "automationId": "a87c384f-8137-4c31-bac7-71e76963b2de",
           "status": "completed", "outputSnapshot": {
               "truncated": False,
               "content": '{"dayDataRead":true,"deliveryComplete":true}',
           }}
    projected = project_run(raw)
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    projected.update(source_id="run:bridge-run", observed_at="2026-12-19T09:01:00Z")
    upsert_observations(db, [projected])
    saved = json.loads(rows(db, "observations")[0]["payload_json"])
    assert saved["outputSnapshot"]["dayDataRead"] is True
    assert saved["outputSnapshot"]["deliveryComplete"] is True
    assert "content" not in saved["outputSnapshot"]
    assert "{\"dayDataRead\"" not in json.dumps(saved)

    malformed = project_run({"id": "free-text", "outputSnapshot": {
        "content": "PILOT-OK FREE_TEXT_SENTINEL"}})
    malformed.update(source_id="run:free-text", observed_at="2026-12-19T09:02:00Z")
    upsert_observations(db, [malformed])
    persisted = json.dumps(rows(db, "observations"))
    assert "FREE_TEXT_SENTINEL" not in persisted
    assert "PILOT-OK" not in persisted
    db.close()

    assert main(["--config-dir", str(ROOT / "config"), "--db", str(db_path), "report", "--json"]) == 0
    report = capsys.readouterr().out
    assert "dayDataRead" not in report
    assert "deliveryComplete" not in report
    assert "content" not in report
    assert "FREE_TEXT_SENTINEL" not in report
    assert "PILOT-OK" not in report


def test_a07_counts_unknown_occurrences_separately_from_known_failures():
    got = evaluate("A07", [
        {"status": "unknown", "scheduled_at": "2026-12-19T01:00:00Z", "evidence_ref": "slot:unknown"},
        {"status": "missed", "scheduled_at": "2026-12-19T02:00:00Z", "evidence_ref": "slot:missed"},
        {"status": "skipped_precheck", "scheduled_at": "2026-12-19T03:00:00Z", "evidence_ref": "slot:skipped"},
        {"status": "expected", "scheduled_at": "2026-12-19T04:00:00Z", "pending": 1},
        {"status": "unknown", "scheduled_at": "2026-12-19T05:00:00Z", "occurrence_kind": "manual"},
    ], {"version": "1.0", "minimum_sample": 1}, window="2026-12-19 UTC")
    assert (got["n"], got["d"], got["status"], got["unknown_count"]) == (1, 3, "n/d", 1)
    assert got["evidence_refs"] == ["slot:missed", "slot:skipped", "slot:unknown"]


def test_a07_zero_and_insufficient_denominators_keep_standard_metric_statuses():
    empty = evaluate("A07", [], {"version": "1.0"}, window="2026-12-19 UTC")
    insufficient = evaluate("A07", [
        {"status": "unknown", "scheduled_at": "2026-12-19T01:00:00Z"},
    ], {"version": "1.0", "minimum_sample": 2}, window="2026-12-19 UTC")
    assert (empty["n"], empty["d"], empty["status"]) == (None, 0, "N/A")
    assert (insufficient["n"], insufficient["d"], insufficient["status"]) == (1, 1, "INSUFFICIENT_BASELINE")


def test_slice2_invalid_predicate_config_has_no_ledger_side_effect(tmp_path, capsys):
    config = tmp_path / "config"
    config.mkdir()
    config.joinpath("metrics.toml").write_text((ROOT / "config/metrics.toml").read_text(encoding="utf-8"), encoding="utf-8")
    config.joinpath("acceptance.toml").write_text('[[acceptance]]\nid="p"\nversion=1\napplies_to={automation_id="a1"}\non_missing_field="NOT_RUN"\nchecks=[{id="c",method="eval",field="body",value="x"}]\n', encoding="utf-8")
    db = tmp_path / "ledger.sqlite"
    assert main(["--config-dir", str(config), "--db", str(db), "evaluate", "--metric", "A04", "--window", "2026-12-19 UTC"]) != 0
    output = capsys.readouterr()
    assert "eval" not in output.out + output.err and "Traceback" not in output.err
    assert not db.exists()


@pytest.mark.parametrize("char", ["\u200b", "\u202e", "\u00ad", "\x01"])
def test_slice2_text_rejects_unicode_format_and_control_characters(tmp_path, char):
    path = tmp_path / "metrics.toml"
    path.write_text('[metrics.X]\nformula="f"\nversion="1"\nwindow="w"\nmissing_rule="' + char + '"\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_metrics(path)


def test_slice2_external_text_is_bounded_and_unknown_fields_are_dropped():
    automation = project_automation({"id": "a", "name": "n" * 140, "secret": "SENTINEL"})
    run = project_run({"id": "r", "workspaceDisplayName": "w" * 140, "runContext": {"kind": "x", "secret": "SENTINEL"},
                       "startedBy": {"sessionId": "s", "secret": "SENTINEL"},
                       "outputSnapshot": {"truncated": False, "secret": "SENTINEL"},
                       "precheckResult": {"exitCode": 0, "secret": "SENTINEL"},
                       "error": {"code": "E", "secret": "SENTINEL"},
                       "usage": {"totalTokens": 3, "secret": "SENTINEL"}})
    assert len(automation["name"]) == len(run["workspaceDisplayName"]) == 128
    assert automation["nameTruncated"] and run["workspaceDisplayNameTruncated"]
    assert "SENTINEL" not in json.dumps([automation, run])
    from orca_ops.cli import _project_report_model
    assert "secret" not in json.dumps(_project_report_model({"metrics": [{"metric_id": "A04", "checks": [{"check_id": "c", "method": "field_eq", "result": "PASS", "evidence_refs": [], "note": "ok", "secret": "SENTINEL"}]}]}))


def test_slice2_window_end_is_excluded():
    got = evaluate("A01", [{"status": "fired", "scheduled_at": "2026-12-20T00:00:00Z", "occurrence_kind": "scheduled"}], window="2026-12-19 UTC")
    assert got["d"] == 0 and got["status"] == "N/A"


def _seed_cli_metric_ledger(db_path):
    db = init_db(db_path)
    upsert_occurrences(db, [{"occurrence_key": "slot-1", "automation_id": "a1", "schedule_revision": "1",
        "scheduled_at": "2026-12-19T09:00:00+00:00", "due_at": "2026-12-19T09:00:00+00:00",
        "timezone": "UTC", "occurrence_kind": "scheduled", "status": "fired", "occurred_at": "2026-12-19T09:01:00+00:00",
        "evidence_ref": "run:r1", "late": 0, "grace_until": "2026-12-19T09:05:00+00:00", "pending": 0, "planned": 1}])
    upsert_observations(db, [{"id": "r1", "automationId": "a1", "source_id": "run:r1", "observed_at": "2026-12-19T09:02:00Z",
        "status": "completed", "startedAt": "2026-12-19T09:01:00Z", "trigger": "scheduled",
        "outputSnapshot": {"truncated": False}, "error": None}])
    db.close()


def _run_cli_metric(db_path, metric, capsys, config_dir=None):
    args = ["--db", str(db_path)]
    if config_dir:
        args += ["--config-dir", str(config_dir)]
    args += ["evaluate", "--metric", metric, "--window", "2026-12-19 UTC", "--json"]
    assert main(args) == 0
    return json.loads(capsys.readouterr().out)


def test_slice2_a01_cli_counts_fired_occurrence_from_real_ledger(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    _seed_cli_metric_ledger(db_path)
    got = _run_cli_metric(db_path, "A01", capsys)
    assert (got["n"], got["d"], got["status"]) == (1, 1, "n/d")


def test_slice2_a02_cli_keeps_occurrence_status_when_run_is_completed(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    _seed_cli_metric_ledger(db_path)
    got = _run_cli_metric(db_path, "A02", capsys)
    assert (got["n"], got["d"], got["status"]) == (1, 1, "n/d")


def test_slice2_a04_cli_counts_due_pass_predicate_from_real_ledger(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    _seed_cli_metric_ledger(db_path)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("metrics.toml").write_text((ROOT / "config/metrics.toml").read_text(encoding="utf-8"), encoding="utf-8")
    config_dir.joinpath("acceptance.toml").write_text('''version = "1.0"\n[[acceptance]]\nid = "test"\nversion = 1\napplies_to = { automation_id = "a1" }\non_missing_field = "NOT_RUN"\nchecks = [\n  { id = "status", method = "field_eq", field = "status", value = "completed" },\n  { id = "snapshot", method = "field_eq", field = "outputSnapshot.truncated", value = false },\n  { id = "no-error", method = "field_falsy", field = "error" },\n]\n''', encoding="utf-8")
    got = _run_cli_metric(db_path, "A04", capsys, config_dir)
    assert (got["n"], got["d"], got["status"]) == (1, 1, "n/d")


def test_t02_completed_run_with_missing_acceptance_field_stays_not_run_in_metrics_and_report(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    pilot_id = "a87c384f-8137-4c31-bac7-71e76963b2de"
    db = init_db(db_path)
    upsert_occurrences(db, [{"occurrence_key": "slot-missing", "automation_id": pilot_id, "schedule_revision": "1",
        "scheduled_at": "2026-12-19T09:00:00+00:00", "due_at": "2026-12-19T09:00:00+00:00",
        "timezone": "UTC", "occurrence_kind": "scheduled", "status": "fired", "occurred_at": "2026-12-19T09:01:00+00:00",
        "evidence_ref": "run:r-missing", "late": 0, "grace_until": "2026-12-19T09:05:00+00:00", "pending": 0, "planned": 1}])
    upsert_observations(db, [{"id": "r-missing", "automationId": pilot_id, "source_id": "run:r-missing",
        "observed_at": "2026-12-19T09:02:00Z", "status": "completed", "startedAt": "2026-12-19T09:01:00Z",
        "error": None}])
    db.close()
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("metrics.toml").write_text((ROOT / "config/metrics.toml").read_text(encoding="utf-8"), encoding="utf-8")
    config_dir.joinpath("acceptance.toml").write_text((ROOT / "config/acceptance.toml").read_text(encoding="utf-8"), encoding="utf-8")

    a04 = _run_cli_metric(db_path, "A04", capsys, config_dir)
    assert (a04["n"], a04["d"], a04["not_run_count"]) == (0, 1, 1)
    snapshot_check = next(check for check in a04["checks"] if check["check_id"] == "snapshot-complete")
    assert (snapshot_check["result"], snapshot_check["evidence_refs"]) == ("NOT_RUN", ["run:r-missing"])
    assert snapshot_check["note"] == "field outputSnapshot.truncated missing"

    a06 = _run_cli_metric(db_path, "A06", capsys, config_dir)
    assert (a06["n"], a06["d"], a06["execution_pass_count"], a06["acceptance_not_run_count"]) == (0, 1, 1, 1)
    assert next(check for check in a06["checks"] if check["check_id"] == "snapshot-complete")["result"] == "NOT_RUN"

    assert main(["--db", str(db_path), "report"]) == 0
    report = capsys.readouterr().out
    assert "snapshot-complete: NOT_RUN (field_eq) evidence=run:r-missing" in report
    assert "NOT_RUN=1" in report


def test_a07_cli_evaluates_unknown_occurrences_from_real_ledger(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    base = {"automation_id": "a1", "schedule_revision": "1", "timezone": "UTC",
        "occurrence_kind": "scheduled", "scheduled_at": "2026-12-19T09:00:00+00:00",
        "due_at": "2026-12-19T09:00:00+00:00", "grace_until": "2026-12-19T09:05:00+00:00",
        "late": 0, "pending": 0, "planned": 1}
    upsert_occurrences(db, [
        {**base, "occurrence_key": "unknown-slot", "status": "unknown", "evidence_ref": None},
        {**base, "occurrence_key": "missed-slot", "scheduled_at": "2026-12-19T10:00:00+00:00",
         "due_at": "2026-12-19T10:00:00+00:00", "grace_until": "2026-12-19T10:05:00+00:00",
         "status": "missed", "evidence_ref": None},
    ])
    db.close()
    got = _run_cli_metric(db_path, "A07", capsys)
    assert (got["metric_id"], got["n"], got["d"], got["status"]) == ("A07", 1, 2, "n/d")
    assert main(["--db", str(db_path), "report"]) == 0
    report = capsys.readouterr().out
    assert "### A07" in report and "- n/d: 1/2" in report and "- Unknown: 1" in report


def test_a06_cli_joint_conditions_and_unknowns_from_real_ledger(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    base = {"automation_id": "a1", "schedule_revision": "1", "timezone": "UTC", "occurrence_kind": "scheduled",
            "scheduled_at": "2026-12-19T09:00:00+00:00", "due_at": "2026-12-19T09:00:00+00:00",
            "grace_until": "2026-12-19T09:05:00+00:00", "late": 0, "pending": 0, "planned": 1}
    rows = [
        ("pass", "fired", "completed", True, False),
        ("not-completed", "fired", "running", True, False),
        ("acceptance-fail", "fired", "completed", True, True),
        ("no-start", "fired", "completed", False, False),
        ("unknown", "unknown", None, False, False),
        ("missed-with-run", "missed", "completed", True, False),
    ]
    occs, runs = [], []
    for key, state, run_status, started, bad_acceptance in rows:
        ref = "run:" + key if run_status else None
        occs.append({**base, "occurrence_key": key, "scheduled_at": f"2026-12-19T09:0{len(occs)}:00+00:00", "due_at": f"2026-12-19T09:0{len(occs)}:00+00:00", "status": state, "evidence_ref": ref})
        if run_status:
            runs.append({"id": key, "automationId": "a1", "source_id": ref, "observed_at": "2026-12-19T10:00:00Z",
                         "status": run_status, "trigger": "scheduled", "startedAt": "2026-12-19T09:01:00Z" if started else None,
                         "outputSnapshot": {"truncated": bad_acceptance}, "error": "failure" if bad_acceptance else None})
    upsert_occurrences(db, occs)
    upsert_observations(db, runs)
    db.close()
    cfg = tmp_path / "config"
    cfg.mkdir()
    cfg.joinpath("metrics.toml").write_text((ROOT / "config/metrics.toml").read_text(encoding="utf-8"), encoding="utf-8")
    cfg.joinpath("acceptance.toml").write_text('''version = "1.0"\n[[acceptance]]\nid = "test"\nversion = 1\napplies_to = { automation_id = "a1" }\non_missing_field = "NOT_RUN"\nchecks = [\n { id = "status", method = "field_eq", field = "status", value = "completed" },\n { id = "snapshot", method = "field_eq", field = "outputSnapshot.truncated", value = false },\n { id = "error", method = "field_falsy", field = "error" },\n]\n''', encoding="utf-8")
    got = _run_cli_metric(db_path, "A06", capsys, cfg)
    assert (got["n"], got["d"], got["unknown_count"]) == (1, 6, 3)
    assert got["execution_pass_count"] == 3 and got["execution_fail_count"] == 0
    assert got["acceptance_pass_count"] == 3 and got["acceptance_not_run_count"] == 1
    assert {x["check_id"] for x in got["checks"]} >= {"execution", "acceptance"}
    assert main(["--db", str(db_path), "report"]) == 0
    report = capsys.readouterr().out
    assert "### A06" in report and "execution: PASS=3, FAIL=0, UNKNOWN=3" in report and "acceptance: PASS=3, NOT_PASS=2, NOT_RUN=1" in report


def test_a06_cli_failed_execution_and_missing_acceptance_stay_separate(tmp_path, capsys):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    upsert_occurrences(db, [{"occurrence_key": "failed-slot", "automation_id": "a1", "schedule_revision": "1",
        "scheduled_at": "2026-12-19T09:00:00+00:00", "due_at": "2026-12-19T09:00:00+00:00",
        "timezone": "UTC", "occurrence_kind": "scheduled", "status": "fired", "occurred_at": "2026-12-19T09:01:00+00:00",
        "evidence_ref": "run:failed", "late": 0, "grace_until": "2026-12-19T09:05:00+00:00", "pending": 0, "planned": 1}])
    upsert_observations(db, [{"id": "failed", "automationId": "a1", "source_id": "run:failed",
        "observed_at": "2026-12-19T09:02:00Z", "status": "failed", "trigger": "scheduled",
        "startedAt": "2026-12-19T09:01:00Z"}])
    db.close()
    cfg = tmp_path / "config"
    cfg.mkdir()
    cfg.joinpath("metrics.toml").write_text((ROOT / "config/metrics.toml").read_text(encoding="utf-8"), encoding="utf-8")
    cfg.joinpath("acceptance.toml").write_text('version = "1.0"\nacceptance = []\n', encoding="utf-8")

    got = _run_cli_metric(db_path, "A06", capsys, cfg)
    assert (got["n"], got["d"], got["execution_fail_count"], got["unknown_count"], got["acceptance_not_run_count"]) == (0, 1, 1, 0, 1)
    assert {item["result"] for item in got["checks"] if item["check_id"] == "execution"} == {"PASS=0, FAIL=1, UNKNOWN=0"}
    assert {item["result"] for item in got["checks"] if item["check_id"] == "acceptance"} == {"PASS=0, NOT_PASS=0, NOT_RUN=1"}

    assert main(["--db", str(db_path), "report"]) == 0
    report = capsys.readouterr().out
    assert "execution: PASS=0, FAIL=1, UNKNOWN=0" in report
    assert "acceptance: PASS=0, NOT_PASS=0, NOT_RUN=1" in report


def test_a06_zero_denominator(tmp_path):
    got = evaluate("A06", [], {"version": "1.0"}, window="2026-12-19 UTC")
    assert (got["n"], got["d"], got["status"]) == (None, 0, "N/A")


def test_slice2_markdown_literal_lint_self_proves_rules():
    md_suffix = "." + "md"
    bad_samples = [
        'def test_doc():\n    text = Path("docs/a' + md_suffix + '").read_text()\n    assert "说明 散文" in text\n',
        '_read = lambda: Path("docs/a' + md_suffix + '").read_text()\nassert "说明 散文" in _read()\n',
        'def load_doc(path):\n    return Path(path).read_text()\ndef test_doc():\n    assert "说明 散文" in load_doc("docs/a' + md_suffix + '")\n',
        'def test_doc():\n    parts = [Path("docs/a' + md_suffix + '").read_text()]\n    assert "说明 散文" in parts[0]\n',
    ]
    for sample in bad_samples:
        assert _markdown_literal_violations(sample)

    legal_samples = [
        'def test_identifier():\n    assert "pages_fetched" in value\n',
        'def test_sentinel():\n    assert "PRIVATE_SENTINEL" not in encoded\n',
        'def test_fixture_path():\n    path = "tests/fixtures/sample' + md_suffix + '"\n    assert path.startswith("tests/fixtures/")\n',
    ]
    for sample in legal_samples:
        assert _markdown_literal_violations(sample) == []

    for path in (ROOT / "tests").glob("test_*.py"):
        violations = _markdown_literal_violations(path.read_text(encoding="utf-8"))
        assert not violations, f"Markdown literals are forbidden in test source {path}: {violations}"
def test_f14_late_event_evaluate_revision_persists_reason(tmp_path):
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    old_occurrence = {"occurrence_key": "late-slot", "occurrence_id": "a1|1|2026-12-19T09:00:00+00:00", "automation_id": "a1", "schedule_revision": "1", "scheduled_at": "2026-12-19T09:00:00+00:00", "due_at": "2026-12-19T09:00:00+00:00", "timezone": "UTC", "occurrence_kind": "scheduled", "status": "missed", "occurred_at": None, "evidence_ref": None, "late": 0, "grace_until": "2026-12-19T09:05:00+00:00", "pending": 0, "planned": 1}
    upsert_occurrences(db, [old_occurrence])
    db.close()
    assert main(["--db", str(db_path), "evaluate", "--window", "2026-12-19 UTC"]) == 0
    db = init_db(db_path)
    previous = rows(db, "metric_results")[0]
    revised = {**old_occurrence, "status": "fired", "occurred_at": "2026-12-19T11:00:00+00:00", "evidence_ref": "orca-run:late-run", "late": 1}
    db = init_db(db_path)
    upsert_occurrences(db, [revised])
    db.close()
    assert main(["--db", str(db_path), "evaluate", "--window", "2026-12-19 UTC"]) == 0
    db = init_db(db_path)
    saved = rows(db, "metric_results")
    assert len(saved) == 2 and saved[-1]["supersedes"] == previous["result_id"]
    assert "late occurrence" in saved[-1]["revision_reason"]
    db.close()


def test_report_cli_projects_synthetic_input(capsys):
    assert main(["report", "--fixture", str(ROOT / "tests/fixtures/report-model.json"), "--json"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("{")
    assert "ops_run_freshness" in output
    assert "SENSITIVE_TITLE_SENTINEL" not in output
    assert "SENSITIVE_BODY_SENTINEL" not in output


@pytest.mark.parametrize(("collector", "payload"), [
    ("runs", {}), ("runs", {"runs": "not-a-list"}),
    ("automations", {}), ("automations", {"automations": {}}),
])
def test_i2_invalid_collection_shapes_raise(monkeypatch, collector, payload):
    monkeypatch.setattr(orca_cli, "run_orca_json", lambda _args: (0, payload))
    with pytest.raises(RuntimeError):
        orca_cli.collect_runs("a1") if collector == "runs" else orca_cli.collect_automations()


def test_i2_nonzero_collection_exit_is_not_empty_success(monkeypatch):
    monkeypatch.setattr(orca_cli, "run_orca_json", lambda _args: (7, {"runs": []}))
    with pytest.raises(RuntimeError):
        orca_cli.collect_runs("a1")


def test_i2_run_collection_failure_is_visible_and_slot_stays_unknown(tmp_path, monkeypatch, capsys):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text("\n".join([
        "[[plan]]", 'automation_id="a1"', "schedule_revision=1", 'timezone="UTC"',
        'rrule="FREQ=HOURLY;BYMINUTE=0"', "grace_minutes=5", 'acceptance_predicate_ref="test"', ""]), encoding="utf-8")
    monkeypatch.setattr("orca_ops.cli.collect_automations", lambda: [{"id": "a1", "source_id": "a1", "observed_at": "2020-01-01T09:06:00Z"}])
    monkeypatch.setattr("orca_ops.cli.collect_runs", lambda _automation_id: (_ for _ in ()).throw(RuntimeError("bad response")))
    db = tmp_path / "ledger.sqlite"
    assert main(["--config-dir", str(config_dir), "--db", str(db), "collect", "--json"]) == 2
    collected = json.loads(capsys.readouterr().out)
    assert collected["status"] == "partial" and collected["collection_failures"] == 1
    assert collected["collection_failure_automation_ids"] == ["a1"]
    assert main(["--config-dir", str(config_dir), "--db", str(db), "reconcile", "--start", "2020-01-01T09:00:00Z", "--end", "2020-01-01T10:00:00Z"]) == 0
    db_conn = init_db(db)
    occurrence = rows(db_conn, "expected_occurrences")[0]
    assert occurrence["status"] == "unknown"
    db_conn.close()
    capsys.readouterr()
    assert main(["--db", str(db), "doctor", "--json"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["coverage"]["collection_failures"] == 1
    assert doctor["coverage"]["collection_failure_automation_ids"] == ["a1"]
    assert main(["--db", str(db), "report", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["model"]["collection"]["collection_failures"] == 1
    assert report["model"]["collection"]["collection_failure_automation_ids"] == ["a1"]


def test_i3_late_run_revises_missed_slot_and_keeps_revision_reason(tmp_path, capsys):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_dir.joinpath("plans.toml").write_text("\n".join([
        "[[plan]]", 'automation_id="a1"', "schedule_revision=1", 'timezone="UTC"',
        'rrule="FREQ=HOURLY;BYMINUTE=0"', "grace_minutes=5", 'acceptance_predicate_ref="test"', ""]), encoding="utf-8")
    config_dir.joinpath("metrics.toml").write_text('[metrics.A01]\nformula="f"\nversion="1"\nwindow="w"\nmissing_rule="unknown"\n', encoding="utf-8")
    db_path = tmp_path / "ledger.sqlite"
    db = init_db(db_path)
    upsert_observations(db, [{"id": "a1", "automationId": "a1", "source_id": "a1", "observed_at": "2020-01-01T09:06:00Z"}])
    db.close()
    args = ["--config-dir", str(config_dir), "--db", str(db_path)]
    assert main(args + ["reconcile", "--start", "2020-01-01T09:00:00Z", "--end", "2020-01-01T10:00:00Z"]) == 0
    assert rows(init_db(db_path), "expected_occurrences")[0]["status"] == "missed"
    assert main(args + ["evaluate", "--window", "2020-01-01 UTC"]) == 0
    capsys.readouterr()
    db = init_db(db_path)
    upsert_observations(db, [{"id": "late-run", "automationId": "a1", "runNumber": 2,
        "scheduledFor": "2020-01-01T09:00:00Z", "startedAt": "2020-01-01T11:00:00Z",
        "trigger": "scheduled", "status": "completed", "source_id": "run:late-run",
        "observed_at": "2020-01-01T11:01:00Z"}], truncated=False)
    db.close()
    assert main(args + ["reconcile", "--start", "2020-01-01T09:00:00Z", "--end", "2020-01-01T10:00:00Z"]) == 0
    db = init_db(db_path)
    assert rows(db, "expected_occurrences")[0]["status"] == "fired"
    db.close()
    assert main(args + ["evaluate", "--window", "2020-01-01 UTC"]) == 0
    results = rows(init_db(db_path), "metric_results")
    assert len(results) == 2 and results[-1]["supersedes"] == results[0]["result_id"]
    assert "late occurrence" in results[-1]["revision_reason"]
