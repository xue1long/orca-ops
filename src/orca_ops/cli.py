"""Command line entry point for the read-only M1 slice."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .adapters.orca_cli import collect_automations, collect_runs
from .config import ConfigError, load_acceptance, load_metrics, load_plans
from .ops.evaluator import MetricError, evaluate, window_bounds
from .ops.acceptance import evaluate_predicate
from .ops.reconciler import build_expected_occurrences
from .ops.report import render
from .storage import append_collection_attempts, init_db, remove_empty_unplanned_rows, rows, upsert_metric_results, upsert_observations, upsert_occurrences
from .archive import ArchiveError, archive_eligible, default_data_root, default_ledger_path, prepare_data_root, replay_preflight


def _readonly_db(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    db = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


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
    archive = sub.add_parser("archive", help="archive eligible metadata to verified UTC compressed shards")
    archive.add_argument("--data-root", type=Path, help="defaults to LOCALAPPDATA/orca-ops")
    archive.add_argument("--json", action="store_true")
    replay = sub.add_parser("replay", help="verify archived replay inputs and version availability")
    replay.add_argument("--data-root", type=Path, help="defaults to LOCALAPPDATA/orca-ops")
    replay.add_argument("--start", required=True, help="inclusive ISO timestamp")
    replay.add_argument("--end", required=True, help="exclusive ISO timestamp")
    replay.add_argument("--current-version", action="store_true", help="explicitly select current metric code")
    replay.add_argument("--json", action="store_true")
    return parser


def _emit(value: Any, as_json: bool) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str) if as_json else value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _project_report_model(raw: dict[str, Any]) -> dict[str, Any]:
    """Allowlist synthetic report input too, so fixture data cannot echo arbitrary text."""
    freshness_fields = ("n", "d", "ratio", "last_success", "coverage", "quality", "truncated", "pages_fetched", "observation_parse_failures", "parse_failure_automation_ids", "collection_failures", "collection_failure_automation_ids")
    metric_fields = ("metric_id", "metric_version", "window", "n", "d", "status", "as_of", "evidence_refs", "exclusions", "exclusion_count", "unknown_count", "not_run_count", "blocked_count", "checks")
    model = {"as_of": raw.get("as_of", "unknown"),
            "freshness": {key: raw["freshness"][key] for key in freshness_fields if key in raw.get("freshness", {})},
            "metrics": [{key: metric[key] for key in metric_fields if key in metric} for metric in raw.get("metrics", []) if isinstance(metric, dict)],
            "occurrence_summary": [{key: item[key] for key in ("automation_id", "generated", "fired", "skipped_precheck", "missed", "pending", "unknown") if key in item} for item in raw.get("occurrence_summary", []) if isinstance(item, dict)],
            "additional_runs": [{key: item[key] for key in ("automation_id", "evidence_ref", "occurrence_kind", "status") if key in item} for item in raw.get("additional_runs", []) if isinstance(item, dict)]}
    for metric, original in zip(model["metrics"], [item for item in raw.get("metrics", []) if isinstance(item, dict)]):
        if isinstance(original.get("checks"), list):
            metric["checks"] = [{key: check[key] for key in ("check_id", "method", "result", "evidence_refs", "note") if key in check}
                                for check in original["checks"] if isinstance(check, dict)]
    if "collection" in raw:
        collection_fields = ("pages_fetched", "truncated", "complete", "observation_parse_failures", "parse_failure_automation_ids", "collection_failures", "collection_failure_automation_ids")
        model["collection"] = {key: raw["collection"][key] for key in collection_fields if key in raw["collection"]}
        if "latest_attempts" in raw["collection"]:
            model["collection"]["latest_attempts"] = [{key: item[key] for key in ("automation_id", "observed_at", "complete", "truncated", "failed", "pages_fetched") if key in item}
                                                        for item in raw["collection"]["latest_attempts"] if isinstance(item, dict)]
    if "completeness_evidence" in raw:
        model["completeness_evidence"] = [{key: item[key] for key in ("automation_id", "scheduled_at", "status", "completeness_observed_at", "completeness_truncated") if key in item} for item in raw["completeness_evidence"] if isinstance(item, dict)]
    return model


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
        if args.command == "replay":
            root = args.data_root or default_data_root()
            result = replay_preflight(root / "data" / "archive", start=args.start, end=args.end,
                                      current_version=args.current_version, executable_commit=_git_head())
            _emit(result, args.json)
            return 0 if result.get("status") == "ready" else 2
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
            predicates = load_acceptance(config_dir / "acceptance.toml") if args.metric == "A04" else []
            db = init_db(args.db)
            occurrences = rows(db, "expected_occurrences")
            observations = rows(db, "observations")
            if args.metric in {"A02", "A04"}:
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
                    if args.metric == "A04":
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
            if args.metric == "A04":
                metric["checks"] = [check for item in occurrences if item.get("checks") for check in item["checks"]]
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
