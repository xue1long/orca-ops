import json
from pathlib import Path

import pytest

from orca_ops.adapters.orca_cli import occurrence_kind_from_trigger, occurrence_status_from_run, project_run
from orca_ops.config import ConfigError, load_metrics, load_plans
from orca_ops.cli import main
from orca_ops.ops.evaluator import MetricError, evaluate
from orca_ops.ops.reconciler import build_expected_occurrences
from orca_ops.ops.report import render
from orca_ops.storage import init_db, rows, upsert_metric_results, upsert_observations, upsert_occurrences

ROOT = Path(__file__).parents[1]


def plans():
    return [{"automation_id": "a1", "schedule_revision": 1, "timezone": "UTC",
             "rrule": "FREQ=HOURLY;BYMINUTE=0", "grace_minutes": 5,
             "acceptance_predicate_ref": "test:A01"}]


def test_a_normal_fire_and_b_missed_are_counted():
    occurrences = build_expected_occurrences(plans(), ("2026-12-19T09:00:00Z", "2026-12-19T11:00:00Z"),
        [{"id": "run1", "automationId": "a1", "scheduledFor": "2026-12-19T09:00:00Z", "startedAt": "2026-12-19T09:01:00Z", "trigger": "scheduled", "status": "completed"}], as_of="2026-12-19T12:00:00Z")
    assert [o["status"] for o in occurrences] == ["fired", "missed"]
    result = evaluate("A01", occurrences, {"version": "1.0", "minimum_sample": 1}, window="day", as_of="2026-12-19T12:00:00Z")
    assert (result["n"], result["d"], result["status"]) == (1, 2, "n/d")


def test_c_replay_is_idempotent():
    db = init_db(":memory:")
    item = build_expected_occurrences(plans(), ("2026-12-19T09:00:00Z", "2026-12-19T10:00:00Z"), as_of="2026-12-19T12:00:00Z")[0]
    upsert_occurrences(db, [item, item])
    assert len(rows(db, "expected_occurrences")) == 1
    assert evaluate("A01", rows(db, "expected_occurrences"), window="day")["d"] == 1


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
    old = evaluate("A01", [{**occurrence, "status": "missed"}], window="day", as_of="2026-12-19T10:00:00Z")
    new = evaluate("A01", [occurrence], window="day", as_of="2026-12-19T12:00:00Z")
    new["supersedes"] = old["result_id"]
    new["revision_reason"] = "late occurrence evidence arrived; recomputed affected window"
    db = init_db(":memory:")
    upsert_metric_results(db, [old, new])
    saved = rows(db, "metric_results")
    assert len(saved) == 2
    assert saved[1]["supersedes"] == old["result_id"]
    assert "late occurrence" in saved[1]["revision_reason"]


def test_f_zero_denominator_is_na_not_zero_or_hundred_percent():
    result = evaluate("A01", [], window="empty")
    markdown = render({"freshness": {}, "metrics": [result]})
    assert result["status"] == "N/A"
    assert "N/A" in markdown
    assert "100%" not in markdown and "0/0" not in markdown


def test_g_insufficient_baseline_is_explicit():
    result = evaluate("A01", [{"status": "fired", "evidence_ref": "run:x"}], {"version": "1.0", "minimum_sample": 3})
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
    result = evaluate("A01", [{"status": "fired", "evidence_ref": "orca-run:r1"}], window="day", as_of="2026-12-19T12:00:00Z")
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
    assert occurrences[0]["status"] == "missed"
    assert occurrences[1]["occurrence_kind"] == "manual" and occurrences[1]["planned"] is False
    result = evaluate("A01", occurrences, window="hour")
    assert (result["n"], result["d"]) == (0, 1)


def test_grace_pending_and_asia_shanghai_slots_are_utc():
    p = [{"automation_id": "daily", "schedule_revision": 1, "timezone": "Asia/Shanghai",
          "rrule": "FREQ=DAILY;BYHOUR=3;BYMINUTE=7", "grace_minutes": 5,
          "acceptance_predicate_ref": "test:A01"}]
    inside_grace = build_expected_occurrences(p, ("2026-12-18T00:00:00Z", "2026-12-19T00:00:00Z"), as_of="2026-12-18T19:09:00Z")
    assert len(inside_grace) == 1
    assert inside_grace[0]["scheduled_at"] == "2026-12-18T19:07:00+00:00"
    assert inside_grace[0]["status"] == "expected" and inside_grace[0]["pending"] is True


def test_report_cli_projects_synthetic_input(capsys):
    assert main(["report", "--fixture", str(ROOT / "tests/fixtures/report-model.json"), "--json"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("{")
    assert "ops_run_freshness" in output
    assert "SENSITIVE_TITLE_SENTINEL" not in output
    assert "SENSITIVE_BODY_SENTINEL" not in output
