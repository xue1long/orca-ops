"""Command line entry point for the read-only M1 slice."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .adapters.orca_cli import collect_automations, collect_runs
from .config import ConfigError, load_acceptance, load_metrics, load_plans
from .ops.evaluator import MetricError, evaluate, window_bounds
from .ops.acceptance import evaluate_predicate
from .ops.reconciler import build_expected_occurrences
from .ops.report import render
from .storage import append_collection_attempts, init_db, remove_empty_unplanned_rows, rows, upsert_metric_results, upsert_observations, upsert_occurrences
from .archive import ArchiveError, CLOSED_ENUMS, ID_RE, archive_eligible, default_data_root, default_ledger_path, open_ledger, prepare_data_root, replay_current, replay_preflight
from .backup import create_backup, restore_backup


def _readonly_db(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    return open_ledger(path, readonly=True)


def _freshness(db: sqlite3.Connection | None) -> dict[str, Any]:
    required = 1
    if db is None:
        return {"n": 0, "d": required, "ratio": "N/A", "last_success": "missing", "coverage": "0/1", "quality": "missing", "observation_parse_failures": 0, "parse_failure_automation_ids": [], "collection_failures": 0, "collection_failure_automation_ids": []}
    observations = rows(db, "observations")
    attempts = rows(db, "collection_attempts")
    latest = _latest_attempts(attempts) if attempts else _latest_collections(observations)
    count = len(latest) if attempts else len(observations)
    last_success = max((str(item["observed_at"]) for item in attempts if not item["failed"]), default=None) if attempts else max((item["observed_at"] for item in latest.values()), default=None)
    truncated = any(item["truncated"] for item in latest.values())
    pages_fetched = sum(item["pages_fetched"] for item in latest.values())
    state = "truncated" if truncated else ("fresh" if count else "missing")
    failures = _parse_failure_summary(observations)
    return {"n": int(count > 0), "d": required, "ratio": "100%" if count else "N/A",
            "last_success": last_success or "missing", "coverage": f"{int(count > 0)}/1", "quality": state,
            "truncated": truncated, "pages_fetched": pages_fetched,
            "latest_attempts": _attempt_view(attempts) if attempts else [], **failures,
            **_collection_failure_summary(observations, attempts)}


def _parse_failure_summary(observations: list[dict[str, Any]]) -> dict[str, Any]:
    failed_ids = set()
    count = 0
    for item in observations:
        try:
            json.loads(item["payload_json"])
        except (json.JSONDecodeError, TypeError):
            count += 1
            failed_ids.add(str(item.get("automation_id", "unknown")))
    return {"observation_parse_failures": count, "parse_failure_automation_ids": sorted(failed_ids)}


def _collection_failure_summary(observations: list[dict[str, Any]], attempts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if attempts:
        failed = [item for item in attempts if item.get("failed")]
        return {"collection_failures": len(failed),
                "collection_failure_automation_ids": sorted({str(item["automation_id"]) for item in failed})}
    failed_ids = set()
    count = 0
    for item in observations:
        try:
            payload = json.loads(item["payload_json"])
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(payload, dict) and payload.get("collection_failed") is True:
            count += 1
            failed_ids.add(str(item.get("automation_id", "unknown")))
    return {"collection_failures": count, "collection_failure_automation_ids": sorted(failed_ids)}


def _latest_attempts(attempts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for item in attempts:
        aid, stamp = str(item["automation_id"]), str(item["observed_at"])
        prior = latest.get(aid)
        if prior is None or stamp > str(prior["observed_at"]):
            latest[aid] = {"automation_id": aid, "observed_at": stamp,
                           "complete": bool(item["complete"]), "truncated": bool(item["truncated"]),
                           "pages_fetched": int(item["pages_fetched"] or 0), "failed": bool(item["failed"])}
    return latest


def _attempt_view(attempts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(_latest_attempts(attempts).values(), key=lambda item: item["automation_id"])


def _latest_collections(observations: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for item in observations:
        automation_id = str(item.get("automation_id", "unknown"))
        stamp = str(item.get("observed_at", ""))
        state = {"observed_at": stamp, "truncated": bool(item.get("truncated")),
                 "pages_fetched": int(item.get("pages_fetched") or 0)}
        prior = latest.get(automation_id)
        if prior is None or stamp > prior["observed_at"]:
            latest[automation_id] = state
        elif stamp == prior["observed_at"]:
            prior["truncated"] = prior["truncated"] or state["truncated"]
            prior["pages_fetched"] = max(prior["pages_fetched"], state["pages_fetched"])
    return latest


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="orca-ops")
    parser.add_argument("--config-dir", type=Path, default=Path("config"))
    parser.add_argument("--db", type=Path, help="SQLite ledger path; defaults under LOCALAPPDATA/orca-ops on Windows")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("collect", "reconcile", "evaluate", "report", "doctor"):
        command = sub.add_parser(name)
        command.add_argument("--json", action="store_true")
    sub.choices["collect"].add_argument("--automation-id", action="append", help="limit run collection; may be repeated")
    sub.choices["reconcile"].add_argument("--start", required=True)
    sub.choices["reconcile"].add_argument("--end", required=True)
    sub.choices["evaluate"].add_argument("--metric", default="A01")
    sub.choices["evaluate"].add_argument("--window", default=None)
    sub.choices["report"].add_argument("--fixture", type=Path, help="read a synthetic report model JSON without writing")
    daily = sub.add_parser("pilot-daily", help="collect today's pilot-hourly run metadata and write a local Markdown report")
    daily.add_argument("--report-dir", type=Path, default=Path("reports"), help="local report directory")
    daily.add_argument("--json", action="store_true")
    archive = sub.add_parser("archive", help="archive eligible metadata to verified UTC compressed shards")
    archive.add_argument("--data-root", type=Path, help="defaults to LOCALAPPDATA/orca-ops")
    archive.add_argument("--json", action="store_true")
    backup = sub.add_parser("backup", help="create a verified SQLite and archive backup batch")
    backup.add_argument("--data-root", type=Path, help="defaults to LOCALAPPDATA/orca-ops")
    backup.add_argument("--destination", type=Path, required=True, help="new backup batch directory")
    backup.add_argument("--json", action="store_true")
    restore = sub.add_parser("restore", help="restore a verified backup into a new isolated data root")
    restore.add_argument("--backup", type=Path, required=True, help="backup batch directory")
    restore.add_argument("--target-root", type=Path, required=True, help="new isolated restore directory")
    restore.add_argument("--json", action="store_true")
    replay = sub.add_parser("replay", help="verify archived replay inputs and version availability")
    replay.add_argument("--data-root", type=Path, help="defaults to LOCALAPPDATA/orca-ops")
    replay.add_argument("--start", required=True, help="inclusive ISO timestamp")
    replay.add_argument("--end", required=True, help="exclusive ISO timestamp")
    replay.add_argument("--current-version", action="store_true", help="explicitly select current metric code")
    replay.add_argument("--metric", default="A01", help="metric to evaluate in an explicit current replay")
    replay.add_argument("--window", help="business window label; defaults to the UTC start date")
    replay.add_argument("--json", action="store_true")
    return parser


def _emit(value: Any, as_json: bool) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str) if as_json else value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _project_report_model(raw: dict[str, Any]) -> dict[str, Any]:
    """Allowlist synthetic report input too, so fixture data cannot echo arbitrary text."""
    freshness_fields = ("n", "d", "ratio", "last_success", "coverage", "quality", "truncated", "pages_fetched", "observation_parse_failures", "parse_failure_automation_ids", "collection_failures", "collection_failure_automation_ids")
    metric_fields = ("metric_id", "metric_version", "window", "n", "d", "status", "as_of", "evidence_refs", "exclusions", "exclusion_count", "unknown_count", "not_run_count", "blocked_count", "checks")
    missing: set[str] = set()
    def keep(source: dict[str, Any], fields: tuple[str, ...], prefix: str) -> dict[str, Any]:
        result = {}
        for key in fields:
            if key not in source:
                continue
            value = source[key]
            safe = _safe_report_value(key, value)
            if safe is None and value is not None:
                missing.add(f"report.{prefix}.{key}")
            else:
                result[key] = safe
        return result
    model = {"as_of": _safe_report_value("as_of", raw.get("as_of", "unknown")),
            "freshness": keep(raw.get("freshness", {}), freshness_fields, "freshness"),
            "metrics": [keep(metric, tuple(key for key in metric_fields if key != "checks"), f"metrics.{index}") for index, metric in enumerate(raw.get("metrics", [])) if isinstance(metric, dict)],
            "occurrence_summary": [keep(item, ("automation_id", "generated", "fired", "skipped_precheck", "missed", "pending", "unknown"), f"occurrence_summary.{index}") for index, item in enumerate(raw.get("occurrence_summary", [])) if isinstance(item, dict)],
            "additional_runs": [keep(item, ("automation_id", "evidence_ref", "occurrence_kind", "status"), f"additional_runs.{index}") for index, item in enumerate(raw.get("additional_runs", [])) if isinstance(item, dict)]}
    for metric, original in zip(model["metrics"], [item for item in raw.get("metrics", []) if isinstance(item, dict)]):
        if isinstance(original.get("exclusions"), list):
            exclusions = []
            for index, item in enumerate(original["exclusions"]):
                if not isinstance(item, dict):
                    missing.add(f"report.metrics.exclusions.{index}")
                    continue
                projected = {}
                reason = _safe_report_value("exclusion_reason", item.get("reason"))
                count = _safe_report_value("count", item.get("count"))
                refs = _safe_report_value("occurrence_refs", item.get("occurrence_refs"))
                if reason is not None:
                    projected["reason"] = reason
                else:
                    missing.add(f"report.metrics.exclusions.{index}.reason")
                if count is not None:
                    projected["count"] = count
                if refs is not None:
                    projected["occurrence_refs"] = refs
                exclusions.append(projected)
            metric["exclusions"] = exclusions
        if isinstance(original.get("checks"), list):
            metric["checks"] = [keep(check, ("check_id", "method", "result", "evidence_refs"), f"metrics.checks.{index}")
                                 for index, check in enumerate(original["checks"]) if isinstance(check, dict)]
            for index, check in enumerate(original["checks"]):
                if isinstance(check, dict) and check.get("note") not in (None, ""):
                    missing.add(f"report.metrics.checks.{index}.note")
    if "collection" in raw:
        collection_fields = ("pages_fetched", "truncated", "complete", "observation_parse_failures", "parse_failure_automation_ids", "collection_failures", "collection_failure_automation_ids")
        model["collection"] = keep(raw["collection"], collection_fields, "collection")
        if "latest_attempts" in raw["collection"]:
            model["collection"]["latest_attempts"] = [keep(item, ("automation_id", "observed_at", "complete", "truncated", "failed", "pages_fetched"), f"collection.latest_attempts.{index}") for index, item in enumerate(raw["collection"]["latest_attempts"]) if isinstance(item, dict)]
    if "completeness_evidence" in raw:
        model["completeness_evidence"] = [keep(item, ("automation_id", "scheduled_at", "status", "completeness_observed_at", "completeness_truncated"), f"completeness_evidence.{index}") for index, item in enumerate(raw["completeness_evidence"]) if isinstance(item, dict)]
    if raw.get("errors"):
        missing.add("report.errors")
    if missing:
        model["input_completeness"] = "partial_missing_data"
        model["missing_dependencies"] = sorted(missing)
    return model


def _safe_report_value(key: str, value: Any) -> Any | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value if key in {"truncated", "complete", "failed", "completeness_truncated"} else None
    if isinstance(value, (int, float)):
        return value if key in {"n", "d", "generated", "fired", "skipped_precheck", "missed", "pending", "unknown", "pages_fetched", "observation_parse_failures", "collection_failures", "unknown_count", "not_run_count", "blocked_count", "exclusion_count", "completeness_truncated", "count"} else None
    if isinstance(value, list):
        if key in {"evidence_refs", "parse_failure_automation_ids", "collection_failure_automation_ids", "occurrence_refs"}:
            return value if all(isinstance(item, str) and ID_RE.fullmatch(item) for item in value) else None
        return None
    if not isinstance(value, str):
        return None
    if key in {"as_of", "last_success", "observed_at", "scheduled_at", "completeness_observed_at"}:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            try:
                return datetime.fromisoformat(value).date().isoformat()
            except ValueError:
                return None
        try:
            _validate_time(value)
            return value
        except ValueError:
            return None
    if key == "window":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2} [A-Za-z][A-Za-z0-9_+./-]{0,63}", value):
            return None
        try:
            datetime.fromisoformat(value[:10])
            ZoneInfo(value.split(" ", 1)[1])
        except (ValueError, ZoneInfoNotFoundError):
            return None
        return value
    if key == "ratio":
        return value if re.fullmatch(r"(?:\d+(?:\.\d+)?%|N/A)", value) else None
    if key in {"quality", "status", "occurrence_kind", "method", "result", "exclusion_reason"}:
        choices = CLOSED_ENUMS.get(key, set()) | {"fresh", "missing", "truncated", "n/d", "ok", "error", "fired", "missed", "expected", "manual", "scheduled", "retry", "pending_or_in_grace"}
        if key == "result" and re.fullmatch(r"(?:PASS=\d+, FAIL=\d+, UNKNOWN=\d+|PASS=\d+, NOT_PASS=\d+, NOT_RUN=\d+)", value):
            return value
        return value if value in choices else None
    if key in {"metric_id", "metric_version", "automation_id", "evidence_ref", "check_id"}:
        return value if ID_RE.fullmatch(value) else None
    if key == "occurrence_refs":
        return [value] if isinstance(value, str) and ID_RE.fullmatch(value) else None
    if key == "count":
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
    return None


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    config_dir = args.config_dir
    explicit_db = args.db is not None
    try:
        if args.command == "archive":
            root = prepare_data_root(args.data_root or default_data_root())
            ledger = args.db or root / "data" / "ledger.sqlite"
            result = archive_eligible(ledger, config_dir, root / "data" / "archive")
            _emit(result, args.json)
            return 0
        if args.command == "backup":
            root = prepare_data_root(args.data_root or default_data_root())
            result = create_backup(root, args.destination, ledger_path=args.db)
            _emit(result, args.json)
            return 0
        if args.command == "restore":
            result = restore_backup(args.backup, args.target_root)
            _emit(result, args.json)
            return 0
        if args.command == "replay":
            root = args.data_root or default_data_root()
            if args.current_version:
                revision = f"current:{_git_head() or uuid.uuid4().hex}"
                result = replay_current(root / "data" / "archive", start=args.start, end=args.end,
                                        metric_id=args.metric, window=args.window, revision=revision)
            else:
                result = replay_preflight(root / "data" / "archive", start=args.start, end=args.end,
                                          executable_commit=_git_head())
            _emit(result, args.json)
            return 0 if result.get("successful") is True else 2
        args.db = args.db or default_ledger_path()
        if args.command in {"collect", "reconcile", "evaluate"} and not explicit_db and __import__("os").environ.get("LOCALAPPDATA"):
            prepare_data_root(default_data_root())
        if args.command == "doctor":
            plans = load_plans(config_dir / "plans.toml")
            metrics = load_metrics(config_dir / "metrics.toml")
            if (config_dir / "acceptance.toml").exists():
                load_acceptance(config_dir / "acceptance.toml")
            db = _readonly_db(args.db)
            coverage = _freshness(db)
            if db:
                db.close()
            _emit({"status": "ok", "orca_cli_available": __import__("shutil").which("orca") is not None,
                   "required_sources": 1, "coverage": coverage, "plan_count": len(plans), "metric_ids": sorted(metrics)}, args.json)
            return 0
        if args.command == "pilot-daily":
            plans = load_plans(config_dir / "plans.toml")
            # T02 is intentionally scoped to the configured hourly pilot only.
            pilot_id = "a87c384f-8137-4c31-bac7-71e76963b2de"
            plan = next((item for item in plans if item["automation_id"] == pilot_id), None)
            if plan is None:
                raise ConfigError("pilot-hourly is not present in plans.toml")
            tz = ZoneInfo(plan["timezone"])
            local_today = datetime.now(tz).date()
            start = datetime.combine(local_today, datetime.min.time(), tzinfo=tz)
            end = datetime.combine(local_today + timedelta(days=1), datetime.min.time(), tzinfo=tz)
            try:
                collected_runs = collect_runs(pilot_id)
            except RuntimeError:
                failed_at = datetime.now(timezone.utc).isoformat()
                db = init_db(args.db)
                try:
                    append_collection_attempts(db, [{"attempt_id": str(uuid.uuid4()),
                        "automation_id": pilot_id, "observed_at": failed_at,
                        "complete": False, "truncated": True, "failed": True}])
                finally:
                    db.close()
                _emit({"status": "partial", "date": local_today.isoformat(),
                       "timezone": plan["timezone"], "collection_failed": True}, args.json)
                return 2
            daily_runs = []
            unassigned_runs = 0
            for run in collected_runs:
                # Orca's source contract uses epoch milliseconds; keep ISO timestamps
                # accepted for existing synthetic and normalized inputs.
                stamp = run.get("startedAt")
                instant = _started_at_datetime(stamp, tz)
                if instant is None:
                    unassigned_runs += 1
                    continue
                if start <= instant < end:
                    run_id = str(run.get("id") or uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(run, sort_keys=True)))
                    run["id"] = run_id
                    run["automationId"] = pilot_id
                    run["source_id"] = f"run:{run_id}"
                    run["observed_at"] = datetime.now(timezone.utc).isoformat()
                    daily_runs.append(run)
            facts = {"dayDataRead": {"true": 0, "false": 0, "not_run": 0},
                     "deliveryComplete": {"true": 0, "false": 0, "not_run": 0}}
            reason_counts = {key: {} for key in facts}
            not_run_patterns = {"both": 0, "day_data_read_only": 0,
                                "delivery_complete_only": 0, "neither": 0}
            for run in daily_runs:
                snapshot = run.get("outputSnapshot")
                snapshot = snapshot if isinstance(snapshot, dict) else {}
                missing = []
                for key in facts:
                    value = snapshot.get(key)
                    facts[key]["true" if value is True else "false" if value is False else "not_run"] += 1
                    if type(value) is not bool:
                        reason_key = "dayDataReadReason" if key == "dayDataRead" else "deliveryCompleteReason"
                        reason = snapshot.get(reason_key, "not_emitted")
                        reason_counts[key][reason] = reason_counts[key].get(reason, 0) + 1
                    if type(value) is not bool:
                        missing.append(key)
                pattern = ("both" if len(missing) == 2 else
                           "day_data_read_only" if missing == ["dayDataRead"] else
                           "delivery_complete_only" if missing == ["deliveryComplete"] else
                           "neither")
                not_run_patterns[pattern] += 1
            day = local_today.isoformat()
            markdown = (f"# pilot-hourly 当日日报\n\n"
                        f"- 日期：{day} ({plan['timezone']})\n"
                        f"- 当日 runs：{len(daily_runs)}\n"
                        f"- 无法按时间归属的 runs：{unassigned_runs}\n"
                        f"- dayDataRead：true {facts['dayDataRead']['true']} / false {facts['dayDataRead']['false']} / NOT_RUN {facts['dayDataRead']['not_run']}\n"
                        f"- deliveryComplete：true {facts['deliveryComplete']['true']} / false {facts['deliveryComplete']['false']} / NOT_RUN {facts['deliveryComplete']['not_run']}\n"
                        f"- NOT_RUN 组合：两项均无有效布尔值 {not_run_patterns['both']}；仅 dayDataRead 缺少 {not_run_patterns['day_data_read_only']}；仅 deliveryComplete 缺少 {not_run_patterns['delivery_complete_only']}；两项均有值 {not_run_patterns['neither']}\n"
                        f"- NOT_RUN 原因：dayDataRead {json.dumps(reason_counts['dayDataRead'], ensure_ascii=False, sort_keys=True)}；deliveryComplete {json.dumps(reason_counts['deliveryComplete'], ensure_ascii=False, sort_keys=True)}\n"
                        f"- 说明：原因仅使用受限枚举；历史记录无原因时归为 not_emitted。\n")
            report_path = args.report_dir / f"pilot-hourly-{day}.md"
            # Persist only adapter-projected records. Stable run IDs make repeat reads
            # idempotent in the existing observations ledger.
            db = init_db(args.db)
            try:
                written = upsert_observations(db, daily_runs)
            finally:
                db.close()
            args.report_dir.mkdir(parents=True, exist_ok=True)
            staged = report_path.with_name(report_path.name + ".tmp")
            staged.write_text(markdown, encoding="utf-8")
            staged.replace(report_path)
            complete = not collected_runs.truncated and unassigned_runs == 0
            result = {"status": "complete" if complete else "partial",
                      "date": day, "timezone": plan["timezone"], "runs": len(daily_runs),
                      "unassigned_runs": unassigned_runs,
                      "observations_upserted": written, "not_run_patterns": not_run_patterns,
                      "not_run_reasons": reason_counts,
                      "report": str(report_path),
                      "truncated": bool(collected_runs.truncated), **facts}
            _emit(result, args.json)
            return 0 if complete else 2
        if args.command == "collect":
            plans = load_plans(config_dir / "plans.toml")
            try:
                projected = collect_automations()
            except RuntimeError:
                selected = [plan for plan in plans if not args.automation_id or plan["automation_id"] in args.automation_id]
                failed_at = datetime.now(timezone.utc).isoformat()
                attempts = [{"attempt_id": str(uuid.uuid4()), "automation_id": plan["automation_id"],
                    "observed_at": failed_at, "complete": False, "truncated": True, "failed": True}
                    for plan in selected]
                db = init_db(args.db)
                written = append_collection_attempts(db, attempts)
                db.close()
                _emit({"observations_upserted": 0, "collection_attempts_appended": written, "collection_failures": len(attempts),
                       "collection_failure_automation_ids": sorted(item["automation_id"] for item in attempts),
                       "status": "partial"}, args.json)
                return 2
            if args.automation_id:
                projected = [item for item in projected if str(item["id"]) in args.automation_id]
            attempts = []
            for automation in list(projected):
                attempted_at = datetime.now(timezone.utc).isoformat()
                try:
                    collected_runs = collect_runs(str(automation["id"]))
                except RuntimeError:
                    attempts.append({"attempt_id": str(uuid.uuid4()), "automation_id": str(automation["id"]),
                        "observed_at": attempted_at, "complete": False, "truncated": True, "failed": True})
                    continue
                automation["collection_truncated"] = bool(automation.get("collection_truncated") or collected_runs.truncated)
                automation["pages_fetched"] = max(int(automation.get("pages_fetched", 1)), collected_runs.pages_fetched)
                attempts.append({"attempt_id": str(uuid.uuid4()), "automation_id": str(automation["id"]),
                    "observed_at": attempted_at, "complete": not automation["collection_truncated"],
                    "truncated": automation["collection_truncated"], "failed": False,
                    "pages_fetched": automation["pages_fetched"]})
                for run in collected_runs:
                    run["collection_truncated"] = bool(automation["collection_truncated"] or run.get("collection_truncated"))
                    run["pages_fetched"] = automation["pages_fetched"]
                    run["id"] = str(run.get("id", ""))
                    run["automationId"] = automation["id"]
                    scheduled_for = run.get("scheduledFor")
                    run["occurrence_id"] = f"{automation['id']}:{scheduled_for}" if scheduled_for else None
                    run["source_id"] = f"run:{run['id']}"
                    run["observed_at"] = datetime.now(timezone.utc).isoformat()
                    projected.append(run)
            db = init_db(args.db)
            run_observations = [item for item in projected if item.get("source_id", "").startswith("run:")]
            written = upsert_observations(db, run_observations)
            append_collection_attempts(db, attempts)
            db.close()
            failures = sum(bool(item.get("failed")) for item in attempts)
            _emit({"observations_upserted": written, "collection_attempts_appended": len(attempts), "collection_failures": failures,
                   "collection_failure_automation_ids": sorted(str(item["automation_id"]) for item in attempts if item.get("failed")),
                   "status": "partial" if failures else "ok"}, args.json)
            return 2 if failures else 0
        if args.command == "reconcile":
            start, end = _validate_time(args.start), _validate_time(args.end)
            plans = load_plans(config_dir / "plans.toml")
            db = init_db(args.db)
            observed = []
            collection_observations = []
            observation_rows = rows(db, "observations")
            attempt_rows = rows(db, "collection_attempts")
            for item in observation_rows:
                try:
                    payload = json.loads(item["payload_json"])
                    observed.append(payload)
                    automation_id = str(item.get("automation_id", payload.get("automationId", payload.get("id", "unknown"))))
                    if not str(item.get("source_id", "")).startswith("run:"):
                        collection_observations.append({"automation_id": automation_id,
                            "observed_at": str(item.get("observed_at", "")),
                            # Database column is authoritative; payload is compatibility-only.
                            "truncated": bool(item.get("truncated"))})
                except json.JSONDecodeError:
                    collection_observations.append({"automation_id": str(item.get("automation_id", "unknown")),
                        "observed_at": str(item.get("observed_at", "")), "truncated": True,
                        "parse_failed": True})
            collection_observations.extend({"automation_id": item["automation_id"], "observed_at": item["observed_at"], "truncated": bool(item["truncated"])} for item in attempt_rows)
            occ = build_expected_occurrences(plans, (start, end), observed, collection_observations=collection_observations)
            remove_empty_unplanned_rows(db)
            written = upsert_occurrences(db, occ)
            db.close()
            _emit({"occurrences_upserted": written, **_parse_failure_summary(observation_rows)}, args.json)
            return 0
        if args.command == "evaluate":
            definitions = load_metrics(config_dir / "metrics.toml")
            if args.metric not in definitions:
                raise MetricError(f"unknown metric_id: {args.metric}")
            window = args.window or f"{datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()} Asia/Shanghai"
            window_bounds(window)
            predicates = load_acceptance(config_dir / "acceptance.toml") if args.metric in {"A04", "A06"} else []
            db = init_db(args.db)
            occurrences = rows(db, "expected_occurrences")
            observations = rows(db, "observations")
            if args.metric in {"A02", "A04", "A06"}:
                payloads = {}
                for observation in observations:
                    try:
                        payload = json.loads(observation["payload_json"])
                        source_id = str(observation["source_id"])
                        payloads[source_id] = payload
                        if source_id.startswith("run:"):
                            payloads["orca-run:" + source_id[4:]] = payload
                    except (json.JSONDecodeError, TypeError):
                        continue
                enriched = []
                by_automation = {item["applies_to"]["automation_id"]: item for item in predicates}
                for occurrence in occurrences:
                    run = payloads.get(str(occurrence.get("evidence_ref") or ""), {})
                    # Occurrence fields (including normalized status) own the top-level
                    # namespace. Raw observation fields stay nested so they cannot shadow it.
                    item = {**occurrence, "run": run}
                    if args.metric in {"A04", "A06"}:
                        predicate = by_automation.get(str(occurrence.get("automation_id")))
                        if predicate:
                            verification = evaluate_predicate(predicate, run, [occurrence.get("evidence_ref")] if occurrence.get("evidence_ref") else [])
                            item["verdict"] = verification["verdict"]
                            item["checks"] = verification["checks"]
                        else:
                            item["verdict"] = "NOT_RUN"
                            item["checks"] = []
                    enriched.append(item)
                occurrences = enriched
            metric = evaluate(args.metric, occurrences, definitions[args.metric], window=window)
            if args.metric in {"A04", "A06"}:
                metric["checks"] = [check for item in occurrences if item.get("checks") for check in item["checks"]]
            if args.metric == "A06":
                metric["checks"] = [
                    {"check_id": "execution", "method": "raw_run_status_and_start_evidence", "result": f"PASS={metric['execution_pass_count']}, FAIL={metric['execution_fail_count']}, UNKNOWN={metric['unknown_count']}"},
                    {"check_id": "acceptance", "method": "versioned_acceptance_predicate", "result": f"PASS={metric['acceptance_pass_count']}, NOT_PASS={metric['acceptance_not_pass_count']}, NOT_RUN={metric['acceptance_not_run_count']}"},
                ] + metric["checks"]
            previous = [item for item in rows(db, "metric_results")
                        if item["metric_id"] == args.metric and item["window"] == window]
            if previous and metric.get("has_late_evidence"):
                predecessor = sorted(previous, key=lambda item: item["as_of"])[-1]
                if predecessor["result_id"] != metric["result_id"]:
                    metric["supersedes"] = predecessor["result_id"]
                    metric["revision_reason"] = "late occurrence evidence arrived; affected window recomputed"
            upsert_metric_results(db, [metric])
            db.close()
            _emit(metric, args.json)
            return 0
        if args.command == "report":
            if args.fixture:
                model = _project_report_model(json.loads(args.fixture.read_text(encoding="utf-8")))
            else:
                db = _readonly_db(args.db)
                metrics = []
                occurrences = []
                if db:
                    latest: dict[str, dict[str, Any]] = {}
                    for row in rows(db, "metric_results"):
                        if row["metric_id"] not in latest or row["as_of"] > latest[row["metric_id"]]["as_of"]:
                            latest[row["metric_id"]] = row
                    for row in latest.values():
                        metrics.append({"metric_id": row["metric_id"], "metric_version": row["metric_version"],
                                        "window": row["window"], "n": row["n"], "d": row["d"],
                                        "status": row["status"], "as_of": row["as_of"],
                                        "exclusions": json.loads(row["exclusions_json"]), "unknown_count": row.get("unknown_count", 0),
                                        "evidence_refs": json.loads(row["evidence_refs_json"]),
                                        "checks": json.loads(row.get("checks_json") or "[]"),
                                        "not_run_count": row.get("not_run_count", 0), "blocked_count": row.get("blocked_count", 0)})
                    occurrences = rows(db, "expected_occurrences")
                counts: dict[str, Counter] = defaultdict(Counter)
                for occurrence in occurrences:
                    if occurrence.get("planned"):
                        counts[occurrence["automation_id"]][occurrence["status"]] += 1
                summaries = [{"automation_id": automation_id, "generated": sum(counter.values()),
                              "fired": counter["fired"], "skipped_precheck": counter["skipped_precheck"],
                              "missed": counter["missed"], "pending": counter["expected"], "unknown": counter["unknown"]}
                             for automation_id, counter in counts.items()]
                extras = [item for item in occurrences if not item.get("planned")]
                model = {"as_of": datetime.now(timezone.utc).isoformat(), "metrics": metrics, "freshness": _freshness(db),
                         "collection": _collection_summary(db),
                         "occurrence_summary": summaries,
                         "completeness_evidence": [{key: item.get(key) for key in ("automation_id", "scheduled_at", "status", "completeness_observed_at", "completeness_truncated")} for item in occurrences if item.get("planned")],
                         "additional_runs": extras}
                if db:
                    db.close()
            markdown = render(model)
            _emit({"markdown": markdown, "model": model} if args.json else markdown, args.json)
            return 0
    except (ArchiveError, ConfigError, MetricError, RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"orca-ops: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print("orca-ops: operation failed", file=sys.stderr)
        return 2
    return 0


def _validate_time(value: str) -> str:
    if len(value) > 64:
        raise ValueError("timestamp is not a valid ISO time")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.isoformat()
    except ValueError:
        raise ValueError("timestamp is not a valid ISO time") from None


def _started_at_datetime(value: Any, tz: ZoneInfo) -> datetime | None:
    """Parse the documented epoch-millisecond field, retaining ISO compatibility."""
    try:
        if type(value) is int:
            utc_value = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=value)
            return utc_value.astimezone(tz)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.astimezone(tz) if parsed.tzinfo is not None else None
    except (OverflowError, ValueError):
        return None
    return None


def _git_head() -> str | None:
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _collection_summary(db: sqlite3.Connection | None) -> dict[str, Any]:
    if db is None:
        return {"pages_fetched": 0, "truncated": False, "complete": False}
    observations = rows(db, "observations")
    attempts = rows(db, "collection_attempts")
    latest = _latest_attempts(attempts) if attempts else _latest_collections(observations)
    pages = sum(item["pages_fetched"] for item in latest.values())
    truncated = any(item["truncated"] for item in latest.values())
    return {"pages_fetched": pages, "truncated": truncated, "complete": bool(latest) and not truncated,
            "latest_attempts": _attempt_view(attempts) if attempts else [],
            **_parse_failure_summary(observations), **_collection_failure_summary(observations, attempts)}


if __name__ == "__main__":
    raise SystemExit(main())
