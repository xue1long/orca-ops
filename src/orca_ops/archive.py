"""Versioned metadata-only archive shards and replay preflight."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import sqlite3
import subprocess
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .adapters.orca_cli import FIELDS_AUTOMATION, FIELDS_RUN

CONTRACT_VERSION = 1
HOT_RETENTION_DAYS = 30
TABLE_FIELDS = {
    "collection_attempts": ("attempt_id", "automation_id", "observed_at", "complete", "truncated", "failed", "pages_fetched"),
    "observations": ("source_id", "automation_id", "observed_at", "payload_json", "truncated", "pages_fetched"),
    "expected_occurrences": ("occurrence_key", "automation_id", "schedule_revision", "scheduled_at", "due_at", "timezone", "occurrence_kind", "status", "occurred_at", "evidence_ref", "late", "grace_until", "pending", "planned", "completeness_observed_at", "completeness_truncated"),
    "metric_results": ("result_id", "metric_id", "metric_version", "window", "n", "d", "exclusions_json", "status", "as_of", "evidence_refs_json", "revision_reason", "supersedes", "unknown_count", "checks_json", "not_run_count", "blocked_count"),
}
TIME_FIELDS = {"collection_attempts": "observed_at", "observations": "observed_at", "expected_occurrences": "scheduled_at", "metric_results": "as_of"}
TOP_LEVEL_FIELDS = set(FIELDS_AUTOMATION) | set(FIELDS_RUN) | {"source_id", "observed_at", "collection_truncated", "pages_fetched", "nameTruncated", "workspaceDisplayNameTruncated", "runContext", "startedBy", "outputSnapshot", "precheckResult", "error", "usage", "triggerSummaryHash", "providerSessionIdHash", "attributionHash"}
NESTED_FIELDS = {"runContext": {"kind", "repoId", "hostId"}, "startedBy": {"sessionId"}, "outputSnapshot": {"format", "capturedAt", "truncated"}, "precheckResult": {"exitCode", "timedOut", "durationMs"}, "error": {"code", "type", "status", "name"}, "usage": {"inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens", "reasoningOutputTokens", "totalTokens", "estimatedCostUsd", "estimatedCostSource", "status", "provider", "model", "unavailableReason", "providerSessionIdHash", "attributionHash"}}


class ArchiveError(ValueError):
    """Archive input, integrity, or contract error."""


def default_data_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise ArchiveError("LOCALAPPDATA is unavailable; pass --data-root explicitly")
    return Path(local) / "orca-ops"


def default_ledger_path() -> Path:
    """Use the owner-approved per-user root when available; retain the legacy portable fallback."""
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "orca-ops" / "data" / "ledger.sqlite" if local else Path("data/ledger.sqlite")


def prepare_data_root(root: str | Path) -> Path:
    """Create the standard directory layout and restrict Windows ACL inheritance."""
    root = Path(root)
    for path in (root, root / "data", root / "data" / "archive", root / "data" / "backups"):
        existed = path.exists()
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt" and not existed:
            _restrict_windows_acl(path)
    return root


def _restrict_windows_acl(path: Path) -> None:
    account = subprocess.run(["whoami"], capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{account}:(OI)(CI)F", "SYSTEM:(OI)(CI)F", "Administrators:(OI)(CI)F"],
                   capture_output=True, text=True, check=True)


def init_archive_schema(db: sqlite3.Connection) -> None:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS archive_markers (
      marker_id TEXT PRIMARY KEY, contract_version INTEGER NOT NULL,
      shard_name TEXT NOT NULL, archived_at TEXT NOT NULL, cutoff_utc TEXT NOT NULL,
      row_count INTEGER NOT NULL, sha256 TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS archive_contract (
      singleton INTEGER PRIMARY KEY CHECK(singleton=1), contract_version INTEGER NOT NULL
    );
    """)
    row = db.execute("SELECT contract_version FROM archive_contract WHERE singleton=1").fetchone()
    if row is None:
        db.execute("INSERT INTO archive_contract(singleton, contract_version) VALUES(1, ?)", (CONTRACT_VERSION,))
    elif row[0] > CONTRACT_VERSION:
        raise ArchiveError("ledger archive contract is newer than this executable")
    elif row[0] < CONTRACT_VERSION:
        # Contract upgrades must be explicit and compatible. This slice has one additive migration.
        db.execute("UPDATE archive_contract SET contract_version=? WHERE singleton=1", (CONTRACT_VERSION,))
    db.commit()


def _stamp(value: Any) -> datetime:
    if not isinstance(value, str) or len(value) > 64:
        raise ArchiveError("archive row has an invalid timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ArchiveError("archive row has an invalid timestamp") from None
    if parsed.tzinfo is None:
        raise ArchiveError("archive row timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _validate_observation(row: dict[str, Any]) -> dict[str, Any]:
    try:
        payload = json.loads(row["payload_json"])
    except (KeyError, json.JSONDecodeError, TypeError):
        raise ArchiveError("sensitive-field/allowlist validation failed; batch retained hot") from None
    if not isinstance(payload, dict) or set(payload) - TOP_LEVEL_FIELDS:
        raise ArchiveError("sensitive-field/allowlist validation failed; batch retained hot")
    for key, value in payload.items():
        if key in NESTED_FIELDS:
            continue
        _validate_scalar(value)
    for key, allowed in NESTED_FIELDS.items():
        if key in payload and payload[key] is not None and (not isinstance(payload[key], dict) or set(payload[key]) - allowed):
            raise ArchiveError("sensitive-field/allowlist validation failed; batch retained hot")
        if isinstance(payload.get(key), dict):
            for value in payload[key].values():
                _validate_scalar(value)
    return {**row, "payload_json": json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))}


def _validate_scalar(value: Any) -> None:
    if value is None or isinstance(value, (bool, int)):
        return
    if isinstance(value, float) and math.isfinite(value):
        return
    if isinstance(value, str) and len(value) <= 2048 and not any(unicodedata.category(char) in {"Cc", "Cf"} for char in value):
        return
    raise ArchiveError("sensitive-field/allowlist validation failed; batch retained hot")


def _read_config(config_dir: Path) -> list[dict[str, Any]]:
    from .config import load_acceptance, load_metrics, load_plans

    snapshots = []
    for name, loader in (("plans.toml", load_plans), ("metrics.toml", load_metrics), ("acceptance.toml", load_acceptance)):
        path = config_dir / name
        if not path.exists() and name == "acceptance.toml":
            snapshots.append({"kind": "config", "name": name, "sha256": None, "value": []})
            continue
        value = loader(path)
        raw = path.read_bytes()
        snapshots.append({"kind": "config", "name": name, "sha256": hashlib.sha256(raw).hexdigest(), "value": value})
    return snapshots


def _git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unavailable"


def archive_eligible(db_path: str | Path, config_dir: str | Path, archive_dir: str | Path, *, as_of: datetime | None = None) -> dict[str, Any]:
    """Write verified UTC day shards, then remove only eligible rows from hot SQLite."""
    now = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = now - timedelta(days=HOT_RETENTION_DAYS)
    config_records = _read_config(Path(config_dir))
    db_path, archive_dir = Path(db_path), Path(archive_dir)
    if not db_path.exists():
        return {"status": "ok", "shards": [], "rows_archived": 0, "cutoff_utc": cutoff.isoformat()}
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    init_archive_schema(db)
    candidates: dict[str, list[dict[str, Any]]] = {}
    ids: dict[str, list[tuple[str, Any]]] = {}
    for table, fields in TABLE_FIELDS.items():
        present = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if not present:
            continue
        rows = db.execute(f"SELECT * FROM {table}").fetchall()
        for dbrow in rows:
            row = dict(dbrow)
            day = _stamp(row[TIME_FIELDS[table]])
            if day >= cutoff:
                continue
            if table == "observations":
                row = _validate_observation(row)
            if set(row) - set(fields):
                # Schema additions require a contract migration; never silently discard them.
                raise ArchiveError(f"{table} schema is not supported by archive contract v{CONTRACT_VERSION}")
            for value in row.values():
                _validate_scalar(value)
            shard_day = day.strftime("%Y-%m-%d")
            candidates.setdefault(shard_day, []).append({"kind": "row", "table": table, "value": {key: row.get(key) for key in fields}})
            ids.setdefault(table, []).append((fields[0], row[fields[0]]))
    if not candidates:
        db.close()
        return {"status": "ok", "shards": [], "rows_archived": 0, "cutoff_utc": cutoff.isoformat()}
    archive_dir.mkdir(parents=True, exist_ok=True)
    conflicts = [f"{day}.jsonl.gz" for day in candidates if (archive_dir / f"{day}.jsonl.gz").exists()]
    if conflicts:
        db.close()
        raise ArchiveError(f"archive shard already exists: {conflicts[0]}; hot rows retained")
    marker_rows = []
    shard_results = []
    commit = _git_commit()
    for day, records in sorted(candidates.items()):
        doc = {"contract_version": CONTRACT_VERSION, "source_commit": commit,
               "generated_at": now.isoformat(), "utc_day": day,
               "metadata_only": True, "records": records + config_records}
        data = (json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        name = f"{day}.jsonl.gz"
        destination = archive_dir / name
        fd, temp_name = tempfile.mkstemp(prefix=f".{day}.", suffix=".tmp", dir=archive_dir)
        try:
            with os.fdopen(fd, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as stream:
                stream.write(data)
            with gzip.open(temp_name, "rb") as stream:
                if stream.read() != data:
                    raise ArchiveError("archive shard integrity verification failed")
            os.replace(temp_name, destination)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        marker_rows.append({"shard": name, "contract_version": CONTRACT_VERSION, "utc_day": day, "source_commit": commit,
                            "sha256": digest, "compressed_sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
                            "row_count": len(records), "record_types": sorted({item["table"] for item in records}),
                            "config_hashes": {item["name"]: item["sha256"] for item in config_records}})
        shard_results.append({"shard": name, "sha256": digest, "rows": len(records)})
    manifest_path = archive_dir / "manifest-v1.json"
    prior_shards = []
    if manifest_path.exists():
        try:
            old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if old_manifest.get("contract_version") != CONTRACT_VERSION or not isinstance(old_manifest.get("shards"), list):
                raise ArchiveError("existing manifest requires a compatible contract migration; hot rows retained")
            prior_shards = old_manifest["shards"]
        except (OSError, json.JSONDecodeError):
            raise ArchiveError("existing archive manifest is invalid; hot rows retained") from None
    manifest = {"contract_version": CONTRACT_VERSION, "generated_at": now.isoformat(), "cutoff_utc": cutoff.isoformat(),
                "application_version": "0.1.0", "shards": prior_shards + marker_rows}
    manifest_data = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    manifest_tmp = archive_dir / ".manifest-v1.tmp"
    manifest_tmp.write_bytes(manifest_data)
    os.replace(manifest_tmp, manifest_path)
    db.execute("BEGIN IMMEDIATE")
    for item in marker_rows:
        db.execute("INSERT INTO archive_markers VALUES(?,?,?,?,?,?,?)",
                   (hashlib.sha256((item["shard"] + item["sha256"]).encode()).hexdigest(), CONTRACT_VERSION,
                    item["shard"], now.isoformat(), cutoff.isoformat(), item["row_count"], item["sha256"]))
    for table, pairs in ids.items():
        key = TABLE_FIELDS[table][0]
        for _, value in pairs:
            db.execute(f"DELETE FROM {table} WHERE {key}=?", (value,))
    db.commit()
    db.close()
    return {"status": "ok", "shards": shard_results, "rows_archived": sum(item["rows"] for item in shard_results),
            "cutoff_utc": cutoff.isoformat(), "manifest": str(manifest_path)}


def replay_preflight(archive_dir: str | Path, *, start: str, end: str, current_version: bool = False,
                     executable_commit: str | None = None) -> dict[str, Any]:
    """Verify complete archive inputs and make version selection explicit."""
    start_dt, end_dt = _stamp(start), _stamp(end)
    if end_dt <= start_dt:
        raise ArchiveError("replay end must be later than start")
    root = Path(archive_dir)
    manifest_path = root / "manifest-v1.json"
    if not manifest_path.exists():
        return {"status": "incomplete_inputs", "missing": ["manifest-v1.json"], "successful": False}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "integrity_failed", "missing": [], "successful": False}
    if manifest.get("contract_version") != CONTRACT_VERSION:
        return {"status": "unavailable_version", "contract_version": manifest.get("contract_version"), "successful": False}
    wanted = {d.strftime("%Y-%m-%d") for d in _days(start_dt, end_dt)}
    entries = {item.get("utc_day"): item for item in manifest.get("shards", []) if isinstance(item, dict)}
    missing, integrity = [], []
    source_commits = set()
    for day in sorted(wanted):
        entry = entries.get(day)
        if not entry:
            missing.append(day)
            continue
        expected_name = f"{day}.jsonl.gz"
        if entry.get("shard") != expected_name:
            integrity.append(day)
            continue
        path = root / expected_name
        if not path.is_file():
            missing.append(day)
            continue
        try:
            compressed = path.read_bytes()
            if len(compressed) > 512 * 1024 * 1024:
                integrity.append(day)
                continue
            with gzip.open(path, "rb") as stream:
                raw = stream.read(256 * 1024 * 1024 + 1)
            if len(raw) > 256 * 1024 * 1024:
                integrity.append(day)
                continue
            doc = json.loads(raw)
        except (OSError, EOFError, gzip.BadGzipFile, json.JSONDecodeError):
            integrity.append(day)
            continue
        records = doc.get("records") if isinstance(doc, dict) else None
        row_records = [record for record in records if isinstance(record, dict) and record.get("kind") == "row"] if isinstance(records, list) else []
        if (hashlib.sha256(compressed).hexdigest() != entry.get("compressed_sha256") or
                hashlib.sha256(raw).hexdigest() != entry.get("sha256") or
                not isinstance(doc, dict) or doc.get("contract_version") != CONTRACT_VERSION or doc.get("utc_day") != day or
                len(row_records) != entry.get("row_count")):
            integrity.append(day)
        else:
            source_commits.add(entry.get("source_commit"))
    if integrity:
        return {"status": "integrity_failed", "days": integrity, "successful": False}
    if missing:
        return {"status": "incomplete_inputs", "missing": missing, "successful": False}
    if current_version:
        selected = "current"
    else:
        selected = "historical"
        required_commits = sorted(value for value in source_commits if value)
        if not executable_commit or len(required_commits) != 1 or executable_commit != required_commits[0]:
            return {"status": "unavailable_version", "required_commits": required_commits,
                    "selected_version": selected, "successful": False}
    return {"status": "ready", "selected_version": selected, "source_commits": sorted(source_commits),
            "days": sorted(wanted), "successful": False, "note": "Preflight only; metric replay execution is not implemented in this candidate."}


def _days(start: datetime, end: datetime):
    day = start.date()
    while datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) < end:
        yield datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
        day += timedelta(days=1)
