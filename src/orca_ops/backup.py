"""Versioned, metadata-only SQLite and archive backup batches."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from .archive import (
    ArchiveError,
    CONTRACT_VERSION,
    _canonical_directory,
    _reject_reparse,
    _restrict_windows_acl,
    _valid_utc_day,
    _validate_directory,
    _validate_windows_acl,
    open_ledger,
    replay_preflight,
)

BACKUP_FORMAT_VERSION = 1
BACKUP_MANIFEST = "backup-manifest-v1.json"
ARCHIVE_MANIFEST = "archive/manifest-v1.json"


def create_backup(data_root: str | Path, destination: str | Path, *,
                  ledger_path: str | Path | None = None) -> dict[str, Any]:
    """Publish one validated batch containing a consistent SQLite and archive snapshot."""
    root = _canonical_directory(Path(data_root), allow_missing=False)
    source_db = _canonical_directory(Path(ledger_path) if ledger_path else root / "data" / "ledger.sqlite",
                                     allow_missing=False)
    if not source_db.is_file():
        raise ArchiveError("backup ledger is not a regular file")
    _validate_directory(root, root)
    _validate_directory(root / "data", root)
    backups_dir = _canonical_directory(root / "data" / "backups", allow_missing=False)
    _validate_directory(backups_dir, root)
    archive_dir = _canonical_directory(root / "data" / "archive", allow_missing=False)
    _validate_directory(archive_dir, root)
    requested = Path(os.path.abspath(destination))
    if requested.exists() or requested.is_symlink():
        raise ArchiveError("backup destination already exists")
    parent = _canonical_directory(requested.parent, allow_missing=False)
    requested = parent / requested.name
    try:
        parent.relative_to(backups_dir)
    except ValueError:
        raise ArchiveError("backup destination must be inside data/backups") from None
    _validate_directory(parent, root)

    stage = Path(tempfile.mkdtemp(prefix=".orca-ops-backup-", dir=parent))
    lock_db: sqlite3.Connection | None = None
    try:
        _secure_new_directory(stage, parent, "backup staging directory")
        # Serialize with archive writers while SQLite's online backup API snapshots
        # the ledger and the related archive files are copied and verified.
        lock_db = open_ledger(source_db, readonly=False)
        lock_db.execute("BEGIN IMMEDIATE")
        snapshot_path = stage / "ledger.sqlite"
        snapshot = sqlite3.connect(snapshot_path)
        source: sqlite3.Connection | None = None
        try:
            source = open_ledger(source_db, readonly=True)
            source.backup(snapshot)
            snapshot.commit()
            if snapshot.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ArchiveError("backup SQLite snapshot failed integrity check")
        finally:
            if source is not None:
                source.close()
            snapshot.close()

        target_archive = stage / "archive"
        target_archive.mkdir()
        _secure_new_directory(target_archive, stage, "backup archive directory")
        _copy_archive_batch(archive_dir, target_archive)
        archive_info = _archive_metadata(target_archive, snapshot_path)
        files = [_file_record(stage, Path("ledger.sqlite"))]
        files.extend(_file_record(stage, Path(ref)) for ref in archive_info["archive_files"])
        files.sort(key=lambda item: item["path"])
        manifest = {
            "format_version": BACKUP_FORMAT_VERSION,
            "batch_id": str(uuid.uuid4()),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "archive_contract_version": archive_info["contract_version"],
            "application_version": archive_info["application_version"],
            "content_refs": {
                "ledger": "ledger.sqlite",
                "archive_manifest": ARCHIVE_MANIFEST,
                "archive_shards": archive_info["archive_shards"],
            },
            "version_refs": {
                "source_commits": archive_info["source_commits"],
                "config_hashes": archive_info["config_hashes"],
            },
            "files": files,
        }
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        (stage / BACKUP_MANIFEST).write_bytes(manifest_bytes)
        _validate_created_file(stage / "ledger.sqlite", stage, "backup ledger file")
        _validate_created_file(stage / BACKUP_MANIFEST, stage, "backup manifest file")
        for shard in archive_info["archive_shards"]:
            _validate_created_file(stage / shard, target_archive, "backup archive shard file")
        _validate_created_file(stage / "archive" / "manifest-v1.json", target_archive,
                               "backup archive index file")
        _validate_backup_batch(stage)
        if requested.exists() or requested.is_symlink():
            raise ArchiveError("backup destination already exists")
        os.rename(stage, requested)
        stage = Path()
        return {"status": "ok", "batch_id": manifest["batch_id"], "destination": str(requested),
                "files": files}
    finally:
        if lock_db is not None:
            if lock_db.in_transaction:
                lock_db.rollback()
            lock_db.close()
        if stage != Path():
            shutil.rmtree(stage, ignore_errors=True)


def restore_backup(backup_dir: str | Path, target_root: str | Path) -> dict[str, Any]:
    """Restore a verified batch into a new, explicit data-root directory."""
    source = _canonical_directory(Path(backup_dir), allow_missing=False)
    target = Path(os.path.abspath(target_root))
    if target.exists() or target.is_symlink():
        raise ArchiveError("restore target must be a new directory")
    parent = _canonical_directory(target.parent, allow_missing=False)
    target = parent / target.name
    if source == target or source in target.parents or target in source.parents:
        raise ArchiveError("restore target must be isolated from the backup source")

    refs = _validate_backup_batch(source)
    _validate_directory(parent, parent)
    stage = Path(tempfile.mkdtemp(prefix=".orca-ops-restore-", dir=parent))
    try:
        _secure_new_directory(stage, parent, "restore staging directory")
        data = stage / "data"
        data.mkdir()
        _secure_new_directory(data, stage, "restored data directory")
        shutil.copyfile(source / refs["ledger"], data / "ledger.sqlite")
        archive = data / "archive"
        archive.mkdir()
        _secure_new_directory(archive, data, "restored archive directory")
        for ref in [refs["archive_manifest"], *refs["archive_shards"]]:
            destination = stage / "data" / ref
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / ref, destination)
            _validate_created_file(destination, destination.parent, "restored archive file")
        _validate_created_file(data / "ledger.sqlite", data, "restored ledger file")
        _archive_metadata(archive, data / "ledger.sqlite")
        if target.exists() or target.is_symlink():
            raise ArchiveError("restore target must be a new directory")
        os.rename(stage, target)
        stage = Path()
        return {"status": "ok", "target_root": str(target), "batch_id": refs["batch_id"]}
    finally:
        if stage != Path():
            shutil.rmtree(stage, ignore_errors=True)


def _copy_archive_batch(source: Path, destination: Path) -> None:
    metadata = _read_archive_manifest(source)
    names = ["manifest-v1.json", *(entry["shard"] for entry in metadata["shards"])]
    expected = set(names)
    actual = {path.name for path in source.iterdir() if path.is_file()}
    if actual != expected or any(path.is_dir() for path in source.iterdir()):
        raise ArchiveError("archive directory does not match its manifest")
    for name in names:
        src = source / name
        _reject_reparse(src)
        shutil.copyfile(src, destination / name)


def _secure_new_directory(path: Path, parent: Path, kind: str) -> None:
    if os.name == "nt":
        # Explicit protection makes all subsequently created files inherit the
        # same restricted ACL, including after the staging directory is renamed.
        _restrict_windows_acl(path)
        _validate_windows_acl(path, kind=kind)
        _validate_windows_acl(parent, kind=f"{kind} parent")


def _validate_created_file(path: Path, parent: Path, kind: str) -> None:
    if os.name == "nt":
        _validate_windows_acl(path, kind=kind, parent_path=parent)


def _read_archive_manifest(archive_dir: Path) -> dict[str, Any]:
    path = archive_dir / "manifest-v1.json"
    if not path.is_file():
        raise ArchiveError("archive manifest is missing")
    _reject_reparse(path)
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ArchiveError("archive manifest is invalid") from None
    if (not isinstance(manifest, dict) or set(manifest) != {
            "contract_version", "generated_at", "cutoff_utc", "application_version", "shards"} or
            isinstance(manifest.get("contract_version"), bool) or
            not isinstance(manifest.get("contract_version"), int) or manifest.get("contract_version") != CONTRACT_VERSION or
            not isinstance(manifest.get("application_version"), str) or not manifest["application_version"] or
            not isinstance(manifest.get("generated_at"), str) or not isinstance(manifest.get("cutoff_utc"), str) or
            not isinstance(manifest.get("shards"), list)):
        raise ArchiveError("archive manifest version or structure is unsupported")
    required_entry_fields = {"shard", "contract_version", "utc_day", "source_commit", "sha256",
                             "compressed_sha256", "row_count", "record_types", "config_hashes",
                             "missing_dependencies", "input_completeness"}
    for entry in manifest["shards"]:
        if (not isinstance(entry, dict) or set(entry) != required_entry_fields or
                isinstance(entry.get("contract_version"), bool) or entry.get("contract_version") != CONTRACT_VERSION or
                not isinstance(entry.get("utc_day"), str) or not _valid_utc_day(entry["utc_day"]) or
                entry.get("shard") != f"{entry.get('utc_day')}.jsonl.gz" or
                not isinstance(entry.get("source_commit"), str) or not entry["source_commit"] or
                not isinstance(entry.get("row_count"), int) or isinstance(entry.get("row_count"), bool) or
                not isinstance(entry.get("record_types"), list) or not isinstance(entry.get("config_hashes"), dict) or
                not isinstance(entry.get("missing_dependencies"), list) or
                entry.get("input_completeness") not in {"complete", "partial_missing_data"}):
            raise ArchiveError("archive manifest entry is invalid")
    return manifest


def _archive_metadata(archive_dir: Path, ledger_path: Path) -> dict[str, Any]:
    manifest = _read_archive_manifest(archive_dir)
    shards: list[str] = []
    commits: set[str] = set()
    configs: dict[str, Any] = {}
    for entry in manifest["shards"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("utc_day"), str):
            raise ArchiveError("archive manifest entry is invalid")
        day = entry["utc_day"]
        checked = replay_preflight(archive_dir, start=f"{day}T00:00:00Z", end=f"{_next_day(day)}T00:00:00Z", current_version=True)
        if checked.get("status") not in {"ready", "partial_missing_data"}:
            raise ArchiveError("archive shard validation failed")
        shard = entry.get("shard")
        shards.append(f"archive/{shard}")
        commits.add(entry["source_commit"])
        configs[day] = entry["config_hashes"]

    db = sqlite3.connect(f"file:{ledger_path.as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"archive_contract", "archive_markers"} <= tables:
            raise ArchiveError("ledger does not contain archive retention metadata")
        contract = db.execute("SELECT contract_version FROM archive_contract WHERE singleton=1").fetchone()
        if contract is None or contract[0] != manifest["contract_version"]:
            raise ArchiveError("ledger archive version reference does not match archive manifest")
        markers = {row["shard_name"]: (row["contract_version"], row["row_count"], row["sha256"])
                   for row in db.execute("SELECT shard_name,contract_version,row_count,sha256 FROM archive_markers")}
        for entry in manifest["shards"]:
            marker = markers.get(entry["shard"])
            if marker != (entry["contract_version"], entry["row_count"], entry["sha256"]):
                raise ArchiveError("ledger retention marker does not match archive manifest")
        if set(markers) != {entry["shard"] for entry in manifest["shards"]}:
            raise ArchiveError("ledger retention markers do not match archive manifest")
    finally:
        db.close()
    return {"archive_files": [ARCHIVE_MANIFEST, *sorted(shards)], "archive_shards": sorted(shards),
            "contract_version": manifest["contract_version"], "application_version": manifest["application_version"],
            "source_commits": sorted(commits), "config_hashes": configs}


def _next_day(day: str) -> str:
    from datetime import date, timedelta

    return (date.fromisoformat(day) + timedelta(days=1)).isoformat()


def _file_record(root: Path, relative: Path) -> dict[str, Any]:
    path = root / relative
    return {"path": relative.as_posix(), "size_bytes": path.stat().st_size, "sha256": _sha256_file(path)}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_backup_batch(root: Path) -> dict[str, Any]:
    manifest_path = root / BACKUP_MANIFEST
    if not manifest_path.is_file():
        raise ArchiveError("backup manifest is missing")
    _reject_reparse(manifest_path)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ArchiveError("backup manifest is invalid") from None
    if (not isinstance(manifest, dict) or set(manifest) != {
            "format_version", "batch_id", "created_at", "archive_contract_version", "application_version",
            "content_refs", "version_refs", "files"} or
            manifest.get("format_version") != BACKUP_FORMAT_VERSION or isinstance(manifest.get("format_version"), bool)):
        raise ArchiveError("backup format version or structure is unsupported")
    if (not isinstance(manifest.get("created_at"), str) or
            isinstance(manifest.get("archive_contract_version"), bool) or
            not isinstance(manifest.get("archive_contract_version"), int) or
            not isinstance(manifest.get("application_version"), str) or not manifest["application_version"]):
        raise ArchiveError("backup version metadata is invalid")
    try:
        if str(uuid.UUID(manifest["batch_id"])) != manifest["batch_id"]:
            raise ValueError
    except (ValueError, TypeError, AttributeError, KeyError):
        raise ArchiveError("backup batch identifier is invalid") from None
    refs = manifest.get("content_refs")
    if (not isinstance(refs, dict) or set(refs) != {"ledger", "archive_manifest", "archive_shards"} or
            refs.get("ledger") != "ledger.sqlite" or refs.get("archive_manifest") != ARCHIVE_MANIFEST or
            not isinstance(refs.get("archive_shards"), list) or
            any(not isinstance(item, str) or not item.startswith("archive/") or
                PurePosixPath(item).name != item[len("archive/"):] or item.count("/") != 1
                for item in refs["archive_shards"]) or refs["archive_shards"] != sorted(set(refs["archive_shards"]))):
        raise ArchiveError("backup content references are invalid")
    file_records = manifest.get("files")
    if not isinstance(file_records, list):
        raise ArchiveError("backup file list is invalid")
    file_refs: dict[str, dict[str, Any]] = {}
    for record in file_records:
        if (not isinstance(record, dict) or set(record) != {"path", "size_bytes", "sha256"} or
                not isinstance(record.get("path"), str) or isinstance(record.get("size_bytes"), bool) or
                not isinstance(record.get("size_bytes"), int) or record["size_bytes"] < 0 or
                not isinstance(record.get("sha256"), str) or len(record["sha256"]) != 64 or
                any(char not in "0123456789abcdef" for char in record["sha256"]) or
                record["path"] in file_refs):
            raise ArchiveError("backup file reference is invalid")
        relative = PurePosixPath(record["path"])
        if relative.is_absolute() or ".." in relative.parts or "\\" in record["path"]:
            raise ArchiveError("backup file path is invalid")
        file_refs[record["path"]] = record
    expected_files = {refs["ledger"], refs["archive_manifest"], *refs["archive_shards"]}
    if set(file_refs) != expected_files:
        raise ArchiveError("backup is incomplete or contains unreferenced files")
    actual_files: set[str] = set()
    for path in root.rglob("*"):
        _reject_reparse(path)
        if path.is_file():
            actual_files.add(path.relative_to(root).as_posix())
        elif not path.is_dir() or path.relative_to(root).as_posix() != "archive":
            raise ArchiveError("backup contains an unsupported filesystem entry")
    if actual_files != expected_files | {BACKUP_MANIFEST}:
        raise ArchiveError("backup content does not match its manifest")
    for relative, record in file_refs.items():
        path = root / PurePosixPath(relative)
        if path.stat().st_size != record["size_bytes"] or _sha256_file(path) != record["sha256"]:
            raise ArchiveError("backup file integrity check failed")
    ledger_path = root / refs["ledger"]
    db = sqlite3.connect(f"file:{ledger_path.as_posix()}?mode=ro", uri=True)
    try:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ArchiveError("backup ledger integrity check failed")
    finally:
        db.close()
    archive_info = _archive_metadata(root / "archive", ledger_path)
    version_refs = manifest.get("version_refs")
    if (manifest.get("archive_contract_version") != archive_info["contract_version"] or
            manifest.get("application_version") != archive_info["application_version"] or
            version_refs != {"source_commits": archive_info["source_commits"],
                             "config_hashes": archive_info["config_hashes"]} or
            refs["archive_shards"] != archive_info["archive_shards"]):
        raise ArchiveError("backup version references do not match archived content")
    return {**refs, "batch_id": manifest["batch_id"]}
