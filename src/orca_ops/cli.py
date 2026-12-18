"""Command line entry point for the read-only M1 slice."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .adapters.orca_cli import collect_automations, collect_runs
from .config import ConfigError, load_metrics, load_plans
from .ops.evaluator import MetricError, evaluate, window_bounds
from .ops.reconciler import build_expected_occurrences
from .ops.report import render
from .storage import init_db, remove_empty_unplanned_rows, rows, upsert_metric_results, upsert_observations, upsert_occurrences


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
    count = len(observations)
    latest = _latest_collections(observations)
    last_success = max((item["observed_at"] for item in latest.values()), default=None)
    truncated = any(item["truncated"] for item in latest.values())
    pages_fetched = sum(item["pages_fetched"] for item in latest.values())
    state = "truncated" if truncated else ("fresh" if count else "missing")
    failures = _parse_failure_summary(observations)
    return {"n": int(count > 0), "d": required, "ratio": "100%" if count else "N/A",
            "last_success": last_success or "missing", "coverage": f"{int(count > 0)}/1", "quality": state,
            "truncated": truncated, "pages_fetched": pages_fetched, **failures,
            **_collection_failure_summary(observations)}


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


def _collection_failure_summary(observations: list[dict[str, Any]]) -> dict[str, Any]:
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
    parser.add_argument("--db", type=Path, default=Path("data/ledger.sqlite"))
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
    return parser


def _emit(value: Any, as_json: bool) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str) if as_json else value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _project_report_model(raw: dict[str, Any]) -> dict[str, Any]:
    """Allowlist synthetic report input too, so fixture data cannot echo arbitrary text."""
    freshness_fields = ("n", "d", "ratio", "last_success", "coverage", "quality", "truncated", "pages_fetched", "observation_parse_failures", "parse_failure_automation_ids", "collection_failures", "collection_failure_automation_ids")
    metric_fields = ("metric_id", "metric_version", "window", "n", "d", "status", "as_of", "evidence_refs", "exclusions", "exclusion_count", "unknown_count")
    model = {"as_of": raw.get("as_of", "unknown"),
            "freshness": {key: raw["freshness"][key] for key in freshness_fields if key in raw.get("freshness", {})},
            "metrics": [{key: metric[key] for key in metric_fields if key in metric} for metric in raw.get("metrics", []) if isinstance(metric, dict)],
            "occurrence_summary": [{key: item[key] for key in ("automation_id", "generated", "fired", "skipped_precheck", "missed", "pending", "unknown") if key in item} for item in raw.get("occurrence_summary", []) if isinstance(item, dict)],
            "additional_runs": [{key: item[key] for key in ("automation_id", "evidence_ref", "occurrence_kind", "status") if key in item} for item in raw.get("additional_runs", []) if isinstance(item, dict)]}
    if "collection" in raw:
        model["collection"] = {key: raw["collection"][key] for key in ("pages_fetched", "truncated", "complete", "observation_parse_failures", "parse_failure_automation_ids", "collection_failures", "collection_failure_automation_ids") if key in raw["collection"]}
    if "completeness_evidence" in raw:
        model["completeness_evidence"] = [{key: item[key] for key in ("automation_id", "scheduled_at", "status", "completeness_observed_at", "completeness_truncated") if key in item} for item in raw["completeness_evidence"] if isinstance(item, dict)]
    return model


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    config_dir = args.config_dir
    try:
        if args.command == "doctor":
            plans = load_plans(config_dir / "plans.toml")
            metrics = load_metrics(config_dir / "metrics.toml")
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
                projected = [{"id": plan["automation_id"], "automationId": plan["automation_id"],
                    "source_id": f"collection-failure:{plan['automation_id']}:{failed_at}",
                    "observed_at": failed_at, "collection_failed": True, "collection_truncated": True}
                    for plan in selected]
                db = init_db(args.db)
                written = upsert_observations(db, projected, truncated=True)
                db.close()
                _emit({"observations_upserted": written, "collection_failures": len(projected),
                       "collection_failure_automation_ids": sorted(item["id"] for item in projected),
                       "status": "partial"}, args.json)
                return 2
            if args.automation_id:
                projected = [item for item in projected if str(item["id"]) in args.automation_id]
            for automation in list(projected):
                try:
                    collected_runs = collect_runs(str(automation["id"]))
                except RuntimeError:
                    automation["collection_failed"] = True
                    automation["collection_truncated"] = True
                    continue
                automation["collection_truncated"] = bool(automation.get("collection_truncated") or collected_runs.truncated)
                automation["pages_fetched"] = max(int(automation.get("pages_fetched", 1)), collected_runs.pages_fetched)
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
            written = upsert_observations(db, projected,
                truncated=any(item.get("collection_truncated", False) for item in projected),
                pages_fetched=max((int(item.get("pages_fetched", 1)) for item in projected), default=0))
            db.close()
            failures = sum(bool(item.get("collection_failed")) for item in projected)
            _emit({"observations_upserted": written, "collection_failures": failures,
                   "collection_failure_automation_ids": sorted(str(item["id"]) for item in projected if item.get("collection_failed")),
                   "status": "partial" if failures else "ok"}, args.json)
            return 2 if failures else 0
        if args.command == "reconcile":
            start, end = _validate_time(args.start), _validate_time(args.end)
            plans = load_plans(config_dir / "plans.toml")
            db = init_db(args.db)
            observed = []
            collection_observations = []
            observation_rows = rows(db, "observations")
            for item in observation_rows:
                try:
                    payload = json.loads(item["payload_json"])
                    observed.append(payload)
                    automation_id = str(item.get("automation_id", payload.get("automationId", payload.get("id", "unknown"))))
                    collection_observations.append({"automation_id": automation_id,
                        "observed_at": str(item.get("observed_at", "")),
                        # Database column is authoritative; payload is compatibility-only.
                        "truncated": bool(item.get("truncated"))})
                except json.JSONDecodeError:
                    collection_observations.append({"automation_id": str(item.get("automation_id", "unknown")),
                        "observed_at": str(item.get("observed_at", "")), "truncated": True,
                        "parse_failed": True})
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
            if args.metric != "A01":
                raise MetricError(f"metric is configured but not implemented in this slice: {args.metric}")
            window = args.window or f"{datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()} Asia/Shanghai"
            window_bounds(window)
            db = init_db(args.db)
            occurrences = rows(db, "expected_occurrences")
            metric = evaluate(args.metric, occurrences, definitions[args.metric], window=window)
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
                                        "evidence_refs": json.loads(row["evidence_refs_json"])})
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
    except (ConfigError, MetricError, RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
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


def _collection_summary(db: sqlite3.Connection | None) -> dict[str, Any]:
    if db is None:
        return {"pages_fetched": 0, "truncated": False, "complete": False}
    observations = rows(db, "observations")
    latest = _latest_collections(observations)
    pages = sum(item["pages_fetched"] for item in latest.values())
    truncated = any(item["truncated"] for item in latest.values())
    return {"pages_fetched": pages, "truncated": truncated, "complete": bool(observations) and not truncated,
            **_parse_failure_summary(observations), **_collection_failure_summary(observations)}


if __name__ == "__main__":
    raise SystemExit(main())
