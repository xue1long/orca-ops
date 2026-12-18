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

from .adapters.orca_cli import collect_automations, collect_runs
from .config import ConfigError, load_metrics, load_plans
from .ops.evaluator import MetricError, evaluate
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
        return {"n": 0, "d": required, "ratio": "N/A", "last_success": "missing", "coverage": "0/1", "quality": "missing"}
    count = db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    row = db.execute("SELECT MAX(observed_at), MAX(truncated), MAX(pages_fetched) FROM observations").fetchone()
    state = "truncated" if row[1] else ("fresh" if count else "missing")
    return {"n": int(count > 0), "d": required, "ratio": "100%" if count else "N/A",
            "last_success": row[0] or "missing", "coverage": f"{int(count > 0)}/1", "quality": state,
            "truncated": bool(row[1]), "pages_fetched": row[2] or 0}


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
    sub.choices["evaluate"].add_argument("--window", default="configured UTC interval")
    sub.choices["report"].add_argument("--fixture", type=Path, help="read a synthetic report model JSON without writing")
    return parser


def _emit(value: Any, as_json: bool) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str) if as_json else value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _project_report_model(raw: dict[str, Any]) -> dict[str, Any]:
    """Allowlist synthetic report input too, so fixture data cannot echo arbitrary text."""
    freshness_fields = ("n", "d", "ratio", "last_success", "coverage", "quality", "truncated", "pages_fetched")
    metric_fields = ("metric_id", "metric_version", "window", "n", "d", "status", "as_of", "evidence_refs")
    return {"as_of": raw.get("as_of", "unknown"),
            "freshness": {key: raw["freshness"][key] for key in freshness_fields if key in raw.get("freshness", {})},
            "metrics": [{key: metric[key] for key in metric_fields if key in metric} for metric in raw.get("metrics", []) if isinstance(metric, dict)],
            "occurrence_summary": [{key: item[key] for key in ("automation_id", "generated", "fired", "skipped_precheck", "missed", "pending", "unknown") if key in item} for item in raw.get("occurrence_summary", []) if isinstance(item, dict)],
            "additional_runs": [{key: item[key] for key in ("automation_id", "evidence_ref", "occurrence_kind", "status") if key in item} for item in raw.get("additional_runs", []) if isinstance(item, dict)]}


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
            projected = collect_automations()
            if args.automation_id:
                projected = [item for item in projected if str(item["id"]) in args.automation_id]
            for automation in list(projected):
                for run in collect_runs(str(automation["id"])):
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
            _emit({"observations_upserted": written}, args.json)
            return 0
        if args.command == "reconcile":
            plans = load_plans(config_dir / "plans.toml")
            db = init_db(args.db)
            observed = []
            for item in rows(db, "observations"):
                try:
                    observed.append(json.loads(item["payload_json"]))
                except json.JSONDecodeError:
                    continue
            occ = build_expected_occurrences(plans, (args.start, args.end), observed)
            remove_empty_unplanned_rows(db)
            written = upsert_occurrences(db, occ)
            db.close()
            _emit({"occurrences_upserted": written}, args.json)
            return 0
        if args.command == "evaluate":
            definitions = load_metrics(config_dir / "metrics.toml")
            if args.metric not in definitions:
                raise MetricError(f"unknown metric_id: {args.metric}")
            if args.metric != "A01":
                raise MetricError(f"metric is configured but not implemented in this slice: {args.metric}")
            db = init_db(args.db)
            occurrences = rows(db, "expected_occurrences")
            metric = evaluate(args.metric, occurrences, definitions[args.metric], window=args.window)
            previous = [item for item in rows(db, "metric_results")
                        if item["metric_id"] == args.metric and item["window"] == args.window]
            if previous and any(item.get("late") for item in occurrences):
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
                         "occurrence_summary": summaries, "additional_runs": extras}
                if db:
                    db.close()
            markdown = render(model)
            _emit({"markdown": markdown, "model": model} if args.json else markdown, args.json)
            return 0
    except (ConfigError, MetricError, RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"orca-ops: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
