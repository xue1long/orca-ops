"""SQLite ledger; stores projected metadata and references only."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable


def init_db(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS observations (
      source_id TEXT PRIMARY KEY, automation_id TEXT NOT NULL, observed_at TEXT NOT NULL,
      payload_json TEXT NOT NULL, truncated INTEGER NOT NULL DEFAULT 0, pages_fetched INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS collection_attempts (
      attempt_id TEXT PRIMARY KEY, automation_id TEXT NOT NULL, observed_at TEXT NOT NULL,
      complete INTEGER NOT NULL, truncated INTEGER NOT NULL, failed INTEGER NOT NULL,
      pages_fetched INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS expected_occurrences (
      occurrence_key TEXT PRIMARY KEY, automation_id TEXT NOT NULL, schedule_revision TEXT NOT NULL,
      scheduled_at TEXT NOT NULL, due_at TEXT NOT NULL, timezone TEXT NOT NULL,
      occurrence_kind TEXT NOT NULL, status TEXT NOT NULL, occurred_at TEXT, evidence_ref TEXT,
      late INTEGER NOT NULL DEFAULT 0, grace_until TEXT, pending INTEGER NOT NULL DEFAULT 0,
      planned INTEGER NOT NULL DEFAULT 1, completeness_observed_at TEXT, completeness_truncated INTEGER
    );
    CREATE TABLE IF NOT EXISTS metric_results (
      result_id TEXT PRIMARY KEY, metric_id TEXT NOT NULL, metric_version TEXT NOT NULL,
      window TEXT NOT NULL, n INTEGER, d INTEGER, exclusions_json TEXT NOT NULL,
      status TEXT NOT NULL, as_of TEXT NOT NULL, evidence_refs_json TEXT NOT NULL,
      revision_reason TEXT, supersedes TEXT, unknown_count INTEGER NOT NULL DEFAULT 0,
      checks_json TEXT NOT NULL DEFAULT '[]', not_run_count INTEGER NOT NULL DEFAULT 0, blocked_count INTEGER NOT NULL DEFAULT 0
    );
    """)
    columns = {row[1] for row in db.execute("PRAGMA table_info(expected_occurrences)")}
    for name, definition in (("grace_until", "TEXT"), ("pending", "INTEGER NOT NULL DEFAULT 0"), ("planned", "INTEGER NOT NULL DEFAULT 1"), ("completeness_observed_at", "TEXT"), ("completeness_truncated", "INTEGER")):
        if name not in columns:
            db.execute(f"ALTER TABLE expected_occurrences ADD COLUMN {name} {definition}")
    metric_columns = {row[1] for row in db.execute("PRAGMA table_info(metric_results)")}
    if "unknown_count" not in metric_columns:
        db.execute("ALTER TABLE metric_results ADD COLUMN unknown_count INTEGER NOT NULL DEFAULT 0")
    for name, definition in (("checks_json", "TEXT NOT NULL DEFAULT '[]'"), ("not_run_count", "INTEGER NOT NULL DEFAULT 0"), ("blocked_count", "INTEGER NOT NULL DEFAULT 0")):
        if name not in metric_columns:
            db.execute(f"ALTER TABLE metric_results ADD COLUMN {name} {definition}")
    db.commit()
    return db


def upsert_observations(db: sqlite3.Connection, observations: Iterable[dict[str, Any]], *, truncated: bool = False, pages_fetched: int = 1) -> int:
    count = 0
    for item in observations:
        source_id = str(item["source_id"])
        db.execute("INSERT INTO observations VALUES(?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET observed_at=excluded.observed_at,payload_json=excluded.payload_json,truncated=excluded.truncated,pages_fetched=excluded.pages_fetched",
                   (source_id, str(item.get("automationId", item["id"])), item["observed_at"], json.dumps(item, separators=(",", ":")), int(item.get("collection_truncated", truncated)), int(item.get("pages_fetched", pages_fetched))))
        count += 1
    db.commit()
    return count


def append_collection_attempts(db: sqlite3.Connection, attempts: Iterable[dict[str, Any]]) -> int:
    """Append one immutable diagnostic row for each collection attempt."""
    items = list(attempts)
    for item in items:
        db.execute("INSERT INTO collection_attempts VALUES(?,?,?,?,?,?,?)",
                   (str(item["attempt_id"]), str(item["automation_id"]), item["observed_at"],
                    int(bool(item.get("complete"))), int(bool(item.get("truncated"))),
                    int(bool(item.get("failed"))), int(item.get("pages_fetched", 0))))
    db.commit()
    return len(items)


def upsert_occurrences(db: sqlite3.Connection, occurrences: Iterable[dict[str, Any]]) -> int:
    items = list(occurrences)
    for item in items:
        db.execute("INSERT INTO expected_occurrences(occurrence_key,automation_id,schedule_revision,scheduled_at,due_at,timezone,occurrence_kind,status,occurred_at,evidence_ref,late,grace_until,pending,planned,completeness_observed_at,completeness_truncated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(occurrence_key) DO UPDATE SET status=excluded.status,occurred_at=excluded.occurred_at,evidence_ref=excluded.evidence_ref,late=excluded.late,grace_until=excluded.grace_until,pending=excluded.pending,planned=excluded.planned,completeness_observed_at=excluded.completeness_observed_at,completeness_truncated=excluded.completeness_truncated",
                   tuple(item.get(key) for key in ("occurrence_key", "automation_id", "schedule_revision", "scheduled_at", "due_at", "timezone", "occurrence_kind", "status", "occurred_at", "evidence_ref", "late", "grace_until", "pending", "planned", "completeness_observed_at", "completeness_truncated")))
    db.commit()
    return len(items)


def remove_empty_unplanned_rows(db: sqlite3.Connection) -> int:
    """Remove malformed extras created from non-run automation metadata in early builds."""
    cursor = db.execute("DELETE FROM expected_occurrences WHERE planned=0 AND occurrence_kind='unknown' AND (evidence_ref IS NULL OR automation_id='unknown')")
    db.commit()
    return cursor.rowcount


def upsert_metric_results(db: sqlite3.Connection, results: Iterable[dict[str, Any]]) -> int:
    items = list(results)
    for item in items:
        db.execute("INSERT OR REPLACE INTO metric_results(result_id,metric_id,metric_version,window,n,d,exclusions_json,status,as_of,evidence_refs_json,revision_reason,supersedes,unknown_count,checks_json,not_run_count,blocked_count) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (item["result_id"], item["metric_id"], item["metric_version"], item["window"], item.get("n"), item.get("d"), json.dumps(item.get("exclusions", [])), item["status"], item["as_of"], json.dumps(item.get("evidence_refs", [])), item.get("revision_reason"), item.get("supersedes"), item.get("unknown_count", 0), json.dumps(item.get("checks", [])), item.get("not_run_count", 0), item.get("blocked_count", 0)))
    db.commit()
    return len(items)


def rows(db: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    if table not in {"observations", "collection_attempts", "expected_occurrences", "metric_results"}:
        raise ValueError("unknown ledger table")
    existing = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if table not in existing:
        return []
    return [dict(row) for row in db.execute(f"SELECT * FROM {table}")]
