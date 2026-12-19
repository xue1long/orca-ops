"""Versioned metadata-only archive shards and replay preflight."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .adapters.orca_cli import FIELDS_AUTOMATION, FIELDS_RUN

CONTRACT_VERSION = 1
HOT_RETENTION_DAYS = 30
TABLE_FIELDS = {
    "collection_attempts": ("attempt_id", "automation_id", "observed_at", "complete", "truncated", "failed", "pages_fetched"),
    "observations": ("source_id", "automation_id", "observed_at", "payload_json", "truncated", "pages_fetched"),
    "expected_occurrences": ("occurrence_key", "automation_id", "schedule_revision", "scheduled_at", "due_at", "timezone", "occurrence_kind", "status", "occurred_at", "evidence_ref", "late", "grace_until", "pending", "planned", "completeness_observed_at", "completeness_truncated"),
    "metric_results": ("result_id", "metric_id", "metric_version", "window", "n", "d", "exclusions_json", "status", "as_of", "evidence_refs_json", "revision_reason", "supersedes", "unknown_count", "checks_json", "not_run_count", "blocked_count"),
}
# Empty metric-result output fields are deliberately excluded by the projection.
HARMLESS_ARCHIVE_OMISSIONS = {"metric_results": {"exclusions_json", "evidence_refs_json", "checks_json", "revision_reason"}}
NULLABLE_TABLE_FIELDS = {
    "expected_occurrences": {"occurred_at", "evidence_ref", "grace_until", "completeness_observed_at", "completeness_truncated"},
    "metric_results": {"n", "d", "revision_reason", "supersedes"},
}
TIME_FIELDS = {"collection_attempts": "observed_at", "observations": "observed_at", "expected_occurrences": "scheduled_at", "metric_results": "as_of"}
TOP_LEVEL_FIELDS = set(FIELDS_AUTOMATION) | set(FIELDS_RUN) | {"source_id", "observed_at", "collection_truncated", "pages_fetched", "nameTruncated", "workspaceDisplayNameTruncated", "runContext", "startedBy", "outputSnapshot", "precheckResult", "error", "usage", "triggerSummaryHash", "providerSessionIdHash", "attributionHash", "title", "sourceContext"}
NESTED_FIELDS = {"runContext": {"kind", "repoId", "hostId"}, "startedBy": {"sessionId"}, "outputSnapshot": {"format", "capturedAt", "truncated", "dayDataRead", "deliveryComplete", "dayDataReadReason", "deliveryCompleteReason", "testSuitePassed", "testedCommit", "content"}, "precheckResult": {"exitCode", "timedOut", "durationMs"}, "error": {"code", "type", "status", "name", "message"}, "usage": {"inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens", "reasoningOutputTokens", "totalTokens", "estimatedCostUsd", "estimatedCostSource", "status", "provider", "model", "unavailableReason", "providerSessionIdHash", "attributionHash"}}
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/|_+-]{0,255}\Z")
CLOSED_ENUMS = {"status": {"completed", "failed", "running", "pending", "fired", "missed", "expected", "unknown", "skipped_precheck", "n/d", "N/A", "PASS", "NOT_RUN", "BLOCKED"},
                "trigger": {"scheduled", "manual", "retry", "unknown"},
                "kind": {"automation", "run", "scheduled", "manual", "retry"},
                "format": {"json", "text", "markdown", "unknown"},
                "method": {"field_eq", "field_falsy", "field_truthy", "field_in"},
                "on_missing_field": {"NOT_RUN", "BLOCKED"}}
TIMESTAMP_FIELDS = {"observed_at", "startedAt", "dispatchedAt", "createdAt", "launchedAt", "scheduledFor", "capturedAt", "scheduled_at", "due_at", "occurred_at", "grace_until", "completeness_observed_at", "as_of"}
NUMERIC_FIELDS = {"runNumber", "exitCode", "durationMs", "inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens", "reasoningOutputTokens", "totalTokens", "estimatedCostUsd", "n", "d", "unknown_count", "not_run_count", "blocked_count", "late", "pending", "planned", "truncated", "complete", "failed", "pages_fetched", "completeness_truncated", "version", "schedule_revision", "minimum_sample", "grace_minutes"}
BOOLEAN_FIELDS = {"enabled", "timedOut", "truncated", "complete", "failed", "pending", "planned", "completeness_truncated"}
STRICT_BOOLEAN_FIELDS = {"dayDataRead", "deliveryComplete", "testSuitePassed"}
STRICT_REASON_FIELDS = {"dayDataReadReason", "deliveryCompleteReason"}
RESULT_REASON_VALUES = {"none", "not_emitted", "invalid_value", "invalid_output", "producer_failed", "not_applicable"}
IDENTIFIER_FIELDS = {"id", "automationId", "automation_id", "source_id", "occurrence_key", "occurrence_id", "attempt_id", "result_id", "metric_id", "metric_version", "testedCommit", "schedule_revision", "timezone", "workspaceId", "repoId", "hostId", "sessionId", "chatSessionId", "terminalSessionId", "terminalPaneKey", "terminalPtyId", "evidence_ref", "supersedes", "field", "acceptance_predicate_ref", "precheck"}
FREE_TEXT_OBSERVATION_FIELDS = {"name", "workspaceDisplayName", "message", "title", "content", "path", "sourceContext", "error"}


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
    """Create and validate the standard layout before returning any storage path."""
    root = _canonical_directory(Path(root), allow_missing=True)
    for path in (root, root / "data", root / "data" / "archive", root / "data" / "backups"):
        existed = path.exists()
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt" and not existed:
            _restrict_windows_acl(path)
        _validate_directory(path, root)
    return root


def _restrict_windows_acl(path: Path) -> None:
    current_sid = _current_windows_sid()
    subprocess.run(["icacls", str(path), "/reset"], capture_output=True, text=True, check=True)
    subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"*{current_sid}:F", "*S-1-5-18:F", "*S-1-5-32-544:F"],
                   capture_output=True, text=True, check=True)


def _windows_acl_snapshot(path: Path) -> dict[str, Any]:
    import ctypes
    from ctypes import wintypes

    owner = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi.GetSecurityDescriptorControl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)]
    advapi.GetSecurityDescriptorControl.restype = wintypes.BOOL
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    get_info = advapi.GetNamedSecurityInfoW
    get_info.argtypes = [wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    get_info.restype = wintypes.DWORD
    advapi.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int]
    advapi.GetAclInformation.restype = wintypes.BOOL
    advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi.GetAce.restype = wintypes.BOOL
    error = get_info(str(path), 1, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if error:
        raise OSError(error, "GetNamedSecurityInfoW failed")
    try:
        control = wintypes.WORD()
        revision = wintypes.DWORD()
        if not advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
            raise ctypes.WinError(ctypes.get_last_error())
        def sid_string(sid: ctypes.c_void_p) -> str:
            out = wintypes.LPWSTR()
            if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(out)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                return out.value
            finally:
                kernel.LocalFree(out)
        class AclSize(ctypes.Structure):
            _fields_ = [("ace_count", wintypes.DWORD), ("bytes", wintypes.DWORD), ("available", wintypes.DWORD)]
        size = AclSize()
        if not advapi.GetAclInformation(dacl, ctypes.byref(size), ctypes.sizeof(size), 2):
            raise ctypes.WinError(ctypes.get_last_error())
        access = []
        for index in range(size.ace_count):
            ace = ctypes.c_void_p()
            if not advapi.GetAce(dacl, index, ctypes.byref(ace)):
                raise ctypes.WinError(ctypes.get_last_error())
            header = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte * 8)).contents
            kind, flags = header[0], header[1]
            mask = int.from_bytes(bytes(header[4:8]), "little")
            if kind not in (0, 1):
                access.append({"sid": "unsupported", "inherited": bool(flags & 0x10), "rights": mask, "type": "Unsupported"})
                continue
            sid_ptr = ctypes.c_void_p(ace.value + 8)
            access.append({"sid": sid_string(sid_ptr), "inherited": bool(flags & 0x10), "rights": mask,
                           "type": "Allow" if kind == 0 else "Deny"})
        return {"ownerSid": sid_string(owner), "protected": bool(control.value & 0x1000), "currentSid": _current_windows_sid(), "access": access}
    finally:
        kernel.LocalFree(descriptor)


def _current_windows_sid() -> str:
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    token = wintypes.HANDLE()
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.GetTokenInformation.restype = wintypes.BOOL
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    process = kernel.GetCurrentProcess()
    if not advapi.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        needed = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, 1, buffer, needed, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.c_void_p.from_buffer(buffer).value
        out = wintypes.LPWSTR()
        if not advapi.ConvertSidToStringSidW(ctypes.c_void_p(sid), ctypes.byref(out)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return out.value
        finally:
            kernel.LocalFree(out)
    finally:
        kernel.CloseHandle(token)


def _acl_entries_restricted(acl: dict[str, Any], *, require_protected: bool) -> bool:
    allowed = {acl.get("currentSid"), "S-1-5-18", "S-1-5-32-544"}
    entries = acl.get("access")
    entries = entries if isinstance(entries, list) else [entries]
    return (acl.get("ownerSid") in allowed and (not require_protected or acl.get("protected") is True) and
            all(isinstance(entry, dict) and entry.get("sid") in allowed and entry.get("type") == "Allow"
                and entry.get("rights") == 0x1F01FF for entry in entries) and
            {entry.get("sid") for entry in entries} == allowed)


def _validate_windows_acl(path: Path, *, kind: str = "data path", parent_path: Path | None = None) -> None:
    try:
        acl = _windows_acl_snapshot(path)
        if acl.get("protected") is True:
            valid = _acl_entries_restricted(acl, require_protected=True)
        elif parent_path is not None:
            parent_acl = _windows_acl_snapshot(parent_path)
            parent_ok = _acl_entries_restricted(parent_acl, require_protected=True)
            inherited = [entry for entry in acl.get("access", []) if entry.get("inherited")]
            parent_entries = {(entry.get("sid"), entry.get("type"), entry.get("rights")) for entry in parent_acl.get("access", [])}
            inherited_ok = all((entry.get("sid"), entry.get("type"), entry.get("rights")) in parent_entries for entry in inherited)
            valid = parent_ok and inherited_ok and _acl_entries_restricted(acl, require_protected=False)
        else:
            valid = False
        if not valid:
            raise ArchiveError(f"{kind} ACL is not restricted to the current user, SYSTEM, and Administrators")
    except ArchiveError:
        raise
    except Exception:
        raise ArchiveError(f"could not verify {kind} ACL; operation stopped") from None


def _canonical_directory(path: Path, *, allow_missing: bool) -> Path:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current = current / part
        if current.exists() or current.is_symlink():
            _reject_reparse(current)
        elif not allow_missing:
            raise ArchiveError("archive path is missing")
    resolved = absolute.resolve(strict=False)
    return resolved


def _reject_reparse(path: Path) -> None:
    try:
        info = path.lstat()
        if path.is_symlink() or getattr(info, "st_file_attributes", 0) & getattr(__import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise ArchiveError("archive path contains a symlink or reparse point")
    except OSError:
        raise ArchiveError("could not validate archive path") from None


def _reject_reparse_if_present(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        raise ArchiveError("could not validate archive path") from None
    _reject_reparse(path)
    return True


def _validate_directory(path: Path, root: Path) -> Path:
    resolved_root = root.resolve(strict=True)
    resolved = path.resolve(strict=True)
    try:
        resolved.relative_to(resolved_root)
    except ValueError:
        raise ArchiveError("archive path escapes the canonical data root") from None
    _canonical_directory(path, allow_missing=False)
    if os.name == "nt":
        _validate_windows_acl(resolved)
    return resolved


def open_ledger(path: str | Path, *, readonly: bool = False) -> sqlite3.Connection:
    """Validate ledger path and ACL before SQLite opens it."""
    if str(path) == ":memory:":
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        return connection
    target = _canonical_directory(Path(path), allow_missing=not readonly)
    if target.exists():
        _reject_reparse(target)
        if os.name == "nt":
            _validate_windows_acl(target, kind="SQLite ledger file", parent_path=target.parent)
    elif readonly:
        raise FileNotFoundError(target)
    if readonly:
        connection = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True)
    else:
        if os.name == "nt":
            _validate_windows_acl(target.parent, kind="SQLite ledger directory")
        connection = sqlite3.connect(target)
    connection.row_factory = sqlite3.Row
    return connection


def _write_manifest_atomic(directory: Path, manifest_path: Path, data: bytes) -> None:
    """Create an exclusive sibling temp after validating the destination directory."""
    canonical = _canonical_directory(directory, allow_missing=False)
    if canonical != directory.resolve(strict=True):
        raise ArchiveError("archive directory changed during manifest publication")
    _validate_directory(canonical, canonical.parent)
    if _reject_reparse_if_present(manifest_path):
        if os.name == "nt":
            _validate_windows_acl(manifest_path, kind="archive manifest file", parent_path=canonical)
    fd, name = tempfile.mkstemp(prefix=".manifest-v1.", suffix=".tmp", dir=canonical)
    temporary = Path(name)
    fd_open = True
    try:
        if os.name == "nt":
            _restrict_windows_acl(temporary)
            _validate_windows_acl(temporary, kind="new archive manifest file", parent_path=canonical)
        _reject_reparse(temporary)
        with os.fdopen(fd, "wb") as stream:
            fd_open = False
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if _canonical_directory(canonical, allow_missing=False) != canonical:
            raise ArchiveError("archive directory changed during manifest publication")
        _reject_reparse_if_present(manifest_path)
        os.replace(temporary, manifest_path)
    finally:
        if fd_open:
            os.close(fd)
        if temporary.exists():
            temporary.unlink()


def _validate_existing_layout(root: Path) -> None:
    root = _canonical_directory(root, allow_missing=False)
    for path in (root, root / "data", root / "data" / "archive", root / "data" / "backups"):
        if not path.exists():
            if path == root / "data" / "backups":
                continue
            raise ArchiveError("archive directory layout is incomplete")
        _validate_directory(path, root)


def init_archive_schema(db: sqlite3.Connection, *, commit: bool = True) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS archive_markers (
      marker_id TEXT PRIMARY KEY, contract_version INTEGER NOT NULL,
      shard_name TEXT NOT NULL, archived_at TEXT NOT NULL, cutoff_utc TEXT NOT NULL,
      row_count INTEGER NOT NULL, sha256 TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS archive_contract (
      singleton INTEGER PRIMARY KEY CHECK(singleton=1), contract_version INTEGER NOT NULL
    )""")
    row = db.execute("SELECT contract_version FROM archive_contract WHERE singleton=1").fetchone()
    if row is None:
        db.execute("INSERT INTO archive_contract(singleton, contract_version) VALUES(1, ?)", (CONTRACT_VERSION,))
    elif row[0] > CONTRACT_VERSION:
        raise ArchiveError("ledger archive contract is newer than this executable")
    elif row[0] < CONTRACT_VERSION:
        # Contract upgrades must be explicit and compatible. This slice has one additive migration.
        db.execute("UPDATE archive_contract SET contract_version=? WHERE singleton=1", (CONTRACT_VERSION,))
    if commit:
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


def _project_observation(row: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    try:
        payload = json.loads(row["payload_json"])
    except (KeyError, json.JSONDecodeError, TypeError):
        raise ArchiveError("sensitive-field/allowlist validation failed; batch retained hot") from None
    if not isinstance(payload, dict) or set(payload) - TOP_LEVEL_FIELDS:
        raise ArchiveError("sensitive-field/allowlist validation failed; batch retained hot")
    projected: dict[str, Any] = {}
    missing: set[str] = set()
    for key, value in payload.items():
        if key.endswith("Hash"):
            if value:
                missing.add(f"observations.{key.removesuffix('Hash')}")
            continue
        if key in FREE_TEXT_OBSERVATION_FIELDS or key.endswith("Truncated") and key.startswith(("name", "workspace")):
            if value not in (None, "", False):
                missing.add(f"observations.{key}")
            continue
        if key in NESTED_FIELDS:
            if value is None:
                continue
            if not isinstance(value, dict) or set(value) - NESTED_FIELDS[key]:
                raise ArchiveError("sensitive-field/allowlist validation failed; batch retained hot")
            nested = {}
            for child, child_value in value.items():
                if key == "error" or (key == "outputSnapshot" and child == "content"):
                    if child_value not in (None, "", False):
                        missing.add(f"observations.error.{child}")
                    continue
                if (child in {"provider", "model", "unavailableReason", "estimatedCostSource"} and
                        child_value is not None and child_value not in CLOSED_ENUMS.get(child, set())):
                    missing.add(f"observations.usage.{child}")
                    continue
                safe = _safe_projected_value(child, child_value)
                if safe is None and child_value is not None:
                    missing.add(f"observations.{key}.{child}")
                elif safe is not None:
                    nested[child] = safe
            if nested:
                projected[key] = nested
            continue
        safe = _safe_projected_value(key, value)
        if safe is None and value is not None:
            missing.add(f"observations.{key}")
        elif safe is not None:
            projected[key] = safe
    outer = {}
    for key, value in row.items():
        if key == "payload_json":
            continue
        safe = _safe_projected_value(key, value)
        if safe is None and value is not None:
            missing.add(f"observations.{key}")
        elif safe is not None:
            outer[key] = safe
    outer["payload_json"] = json.dumps(projected, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return outer, sorted(missing)


def _safe_projected_value(key: str, value: Any) -> Any | None:
    if value is None:
        return value
    if key in TIMESTAMP_FIELDS:
        if not isinstance(value, str):
            return None
        return _stamp(value).isoformat().replace("+00:00", "Z")
    if key in CLOSED_ENUMS:
        if not isinstance(value, str):
            return None
        return value if value in CLOSED_ENUMS[key] else None
    if key in IDENTIFIER_FIELDS:
        if key == "timezone":
            if not isinstance(value, str):
                return None
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                return None
            return value
        if key == "schedule_revision" and isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        return value if isinstance(value, str) and ID_RE.fullmatch(value) else None
    if key in BOOLEAN_FIELDS:
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in {0, 1}:
            return bool(value)
        return None
    if key in STRICT_BOOLEAN_FIELDS:
        return value if type(value) is bool else None
    if key in STRICT_REASON_FIELDS:
        return value if type(value) is str and value in RESULT_REASON_VALUES else None
    if key in NUMERIC_FIELDS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return value if not isinstance(value, float) or math.isfinite(value) else None
    return None


def _project_config(name: str, value: Any) -> tuple[Any, list[str]]:
    missing: set[str] = set()
    if name == "plans.toml":
        projected = []
        for plan in value:
            item = {}
            for key in ("automation_id", "schedule_revision", "timezone", "grace_minutes", "acceptance_predicate_ref"):
                if key not in plan:
                    continue
                safe = _safe_projected_value(key, plan[key])
                if safe is None and plan[key] is not None:
                    missing.add(f"config.plans.{plan.get('automation_id', 'unknown')}.{key}")
                else:
                    item[key] = safe
            try:
                rule = plan.get("rrule", "")
                if not re.fullmatch(r"FREQ=(?:HOURLY|DAILY)(?:;BY(?:MINUTE|HOUR)=[0-9]+){0,2}", rule):
                    raise ValueError
                item["rrule"] = rule
                if "precheck" in plan and ID_RE.fullmatch(plan["precheck"]):
                    item["precheck"] = plan["precheck"]
            except (TypeError, ValueError):
                missing.add(f"config.plans.{plan.get('automation_id', 'unknown')}.rrule")
            projected.append(item)
        return projected, sorted(missing)
    if name == "metrics.toml":
        projected = {}
        for metric_id, metric in value.items():
            safe_metric = {}
            if ID_RE.fullmatch(metric_id):
                if isinstance(metric.get("version"), str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", metric["version"]):
                    safe_metric["version"] = metric["version"]
                else:
                    missing.add(f"config.metrics.{metric_id}.version")
                if "source_fields" in metric:
                    safe_sources = [entry for entry in metric["source_fields"] if isinstance(entry, str) and ID_RE.fullmatch(entry)]
                    safe_metric["source_fields"] = safe_sources
                    if len(safe_sources) != len(metric["source_fields"]):
                        missing.add(f"config.metrics.{metric_id}.source_fields")
                if "minimum_sample" in metric:
                    safe_metric["minimum_sample"] = metric["minimum_sample"]
                projected[metric_id] = safe_metric
            else:
                missing.add("config.metrics.invalid_identifier")
            for field in ("formula", "definition", "evidence_index", "inclusion_rule", "missing_rule", "owner", "threshold", "window", "timezone"):
                if field in metric:
                    missing.add(f"config.metrics.{metric_id}.{field}")
        return projected, sorted(missing)
    if name == "acceptance.toml":
        projected = []
        for predicate in value:
            item = {key: predicate[key] for key in ("id", "version", "on_missing_field") if key in predicate}
            applies = predicate.get("applies_to")
            automation_id = applies.get("automation_id") if isinstance(applies, dict) else None
            if isinstance(automation_id, str) and ID_RE.fullmatch(automation_id):
                item["applies_to"] = {"automation_id": automation_id}
            else:
                missing.add(f"config.acceptance.{predicate.get('id', 'unknown')}.applies_to.automation_id")
            checks = []
            for check in predicate.get("checks", []):
                safe = {key: check[key] for key in ("id", "method", "field") if key in check}
                for field in ("value", "values"):
                    if field not in check:
                        continue
                    raw_values = check[field] if isinstance(check[field], list) else [check[field]]
                    if all(isinstance(entry, (bool, int, float)) and not isinstance(entry, str) for entry in raw_values):
                        safe[field] = check[field]
                    elif all(isinstance(entry, str) and entry in CLOSED_ENUMS.get(check.get("field", ""), set()) for entry in raw_values):
                        safe[field] = check[field]
                    else:
                        missing.add(f"config.acceptance.{predicate.get('id', 'unknown')}.{check.get('id', 'unknown')}.{field}")
                checks.append(safe)
            item["checks"] = checks
            projected.append(item)
        return projected, sorted(missing)
    raise ArchiveError("unsupported configuration snapshot")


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
            snapshots.append({"kind": "config", "name": name, "sha256": None, "value": [], "missing_dependencies": []})
            continue
        value = loader(path)
        projected, missing = _project_config(name, value)
        raw = path.read_bytes()
        snapshots.append({"kind": "config", "name": name, "sha256": hashlib.sha256(raw).hexdigest(), "value": projected,
                          "missing_dependencies": missing})
    return snapshots


def _project_row(table: str, row: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    if table == "observations":
        projected, missing = _project_observation(row)
        return projected, missing
    projected = {}
    missing = []
    for key, value in row.items():
        if key in {"exclusions_json", "evidence_refs_json", "checks_json", "revision_reason"}:
            if value not in (None, "", "[]"):
                missing.append(f"{table}.{key}")
            continue
        safe = _safe_projected_value(key, value)
        if safe is None and value is not None:
            missing.append(f"{table}.{key}")
        else:
            projected[key] = safe
    return projected, sorted(missing)


def _git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unavailable"


def archive_eligible(db_path: str | Path, config_dir: str | Path, archive_dir: str | Path, *, as_of: datetime | None = None) -> dict[str, Any]:
    archive_dir = Path(archive_dir)
    root = archive_dir.parent.parent if archive_dir.parent.name == "data" else archive_dir.parent
    if archive_dir.parent.name == "data":
        root = prepare_data_root(root)
    else:
        root.mkdir(parents=True, exist_ok=True)
        _validate_directory(root, root)
        archive_dir.mkdir(parents=True, exist_ok=True)
        _validate_directory(archive_dir, root)
    db_path = _canonical_directory(Path(db_path), allow_missing=True)
    if db_path.exists():
        _validate_directory(db_path.parent, root if db_path.parent.is_relative_to(root) else db_path.parent)
        if os.name == "nt":
            _validate_windows_acl(db_path, kind="SQLite ledger file", parent_path=db_path.parent)
    return _archive_eligible_locked(db_path, config_dir, archive_dir, as_of=as_of)


def _archive_eligible_locked(db_path: str | Path, config_dir: str | Path, archive_dir: str | Path, *, as_of: datetime | None = None) -> dict[str, Any]:
    """Write verified UTC day shards, then remove only eligible rows from hot SQLite."""
    now = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = now - timedelta(days=HOT_RETENTION_DAYS)
    config_records = _read_config(Path(config_dir))
    db_path, archive_dir = Path(db_path), Path(archive_dir)
    if not db_path.exists():
        return {"status": "ok", "shards": [], "rows_archived": 0, "cutoff_utc": cutoff.isoformat()}
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    db.execute("BEGIN IMMEDIATE")
    init_archive_schema(db, commit=False)
    candidates: dict[str, list[dict[str, Any]]] = {}
    dependencies_by_day: dict[str, set[str]] = {}
    ids: dict[str, list[tuple[str, Any]]] = {}
    config_missing = {dependency for record in config_records for dependency in record.get("missing_dependencies", [])}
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
            if set(row) - set(fields):
                # Schema additions require a contract migration; never silently discard them.
                raise ArchiveError(f"{table} schema is not supported by archive contract v{CONTRACT_VERSION}")
            shard_day = day.strftime("%Y-%m-%d")
            projected, missing = _project_row(table, row)
            candidates.setdefault(shard_day, []).append({"kind": "row", "table": table, "value": projected})
            dependencies_by_day.setdefault(shard_day, set()).update(config_missing)
            dependencies_by_day[shard_day].update(missing)
            ids.setdefault(table, []).append((fields[0], row[fields[0]]))
    if not candidates:
        db.commit()
        db.close()
        return {"status": "ok", "shards": [], "rows_archived": 0, "cutoff_utc": cutoff.isoformat()}
    archive_dir.mkdir(parents=True, exist_ok=True)
    marker_rows = []
    shard_results = []
    commit = _git_commit()
    manifest_path = archive_dir / "manifest-v1.json"
    prior_shards = []
    if _reject_reparse_if_present(manifest_path):
        if os.name == "nt":
            _validate_windows_acl(manifest_path, kind="archive manifest file", parent_path=archive_dir)
        try:
            old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if (not isinstance(old_manifest, dict) or old_manifest.get("contract_version") != CONTRACT_VERSION or
                    not isinstance(old_manifest.get("shards"), list) or
                    set(old_manifest) - {"contract_version", "generated_at", "cutoff_utc", "application_version", "shards"} or
                    any(not isinstance(item, dict) or set(item) - {"shard", "contract_version", "utc_day", "source_commit", "sha256", "compressed_sha256", "row_count", "record_types", "config_hashes", "missing_dependencies", "input_completeness"} for item in old_manifest["shards"])):
                raise ArchiveError("existing manifest requires a compatible contract migration; hot rows retained")
            prior_shards = old_manifest["shards"]
        except (OSError, json.JSONDecodeError):
            raise ArchiveError("existing archive manifest is invalid; hot rows retained") from None
    for day, records in sorted(candidates.items()):
        doc = {"contract_version": CONTRACT_VERSION, "source_commit": commit,
               "generated_at": now.isoformat(), "utc_day": day,
               "metadata_only": True, "records": records + config_records,
               "missing_dependencies": sorted(dependencies_by_day.get(day, set()))}
        data = (json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        name = f"{day}.jsonl.gz"
        destination = archive_dir / name
        if destination.exists():
            _reject_reparse(destination)
            if os.name == "nt":
                _validate_windows_acl(destination, kind="archive shard file", parent_path=archive_dir)
            try:
                with gzip.open(destination, "rb") as stream:
                    existing = json.loads(stream.read(256 * 1024 * 1024 + 1))
                existing_rows = [record for record in existing.get("records", []) if record.get("kind") == "row"]
                if (not isinstance(existing, dict) or existing.get("contract_version") != CONTRACT_VERSION or
                        existing.get("metadata_only") is not True or existing.get("utc_day") != day or
                        not isinstance(existing.get("source_commit"), str) or not existing["source_commit"] or
                        existing.get("records") != records + config_records or existing_rows != records or
                        existing.get("missing_dependencies") != sorted(dependencies_by_day.get(day, set()))):
                    raise ArchiveError("orphan archive shard does not match retained hot rows")
            except (OSError, EOFError, gzip.BadGzipFile, json.JSONDecodeError, AttributeError):
                raise ArchiveError("orphan archive shard cannot be safely reconciled; hot rows retained") from None
            digest = hashlib.sha256(gzip.decompress(destination.read_bytes())).hexdigest()
            prior_entry = next((item for item in prior_shards if item.get("utc_day") == day), None)
            compressed_digest = hashlib.sha256(destination.read_bytes()).hexdigest()
            record_types = sorted({item["table"] for item in records})
            config_hashes = {item["name"]: item["sha256"] for item in config_records}
            if prior_entry is not None and (prior_entry.get("shard") != name or prior_entry.get("sha256") != digest or
                                            prior_entry.get("compressed_sha256") != compressed_digest or
                                            prior_entry.get("row_count") != len(records) or
                                            prior_entry.get("source_commit") != existing["source_commit"] or
                                            prior_entry.get("contract_version") != CONTRACT_VERSION or
                                            prior_entry.get("record_types") != record_types or
                                            prior_entry.get("config_hashes") != config_hashes or
                                            prior_entry.get("missing_dependencies") != sorted(dependencies_by_day.get(day, set()))):
                raise ArchiveError("manifest entry does not match retained shard; hot rows retained")
            marker_rows.append({"shard": name, "contract_version": CONTRACT_VERSION, "utc_day": day,
                                "source_commit": existing.get("source_commit", commit), "sha256": digest,
                                "compressed_sha256": compressed_digest,
                                "row_count": len(records), "record_types": record_types,
                                "config_hashes": config_hashes,
                                "missing_dependencies": sorted(dependencies_by_day.get(day, set())),
                                "input_completeness": "partial_missing_data" if dependencies_by_day.get(day) else "complete"})
            shard_results.append({"shard": name, "sha256": digest, "rows": len(records)})
            continue
        fd, temp_name = tempfile.mkstemp(prefix=f".{day}.", suffix=".tmp", dir=archive_dir)
        try:
            with os.fdopen(fd, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as stream:
                stream.write(data)
            with gzip.open(temp_name, "rb") as stream:
                if stream.read() != data:
                    raise ArchiveError("archive shard integrity verification failed")
            if os.name == "nt":
                _restrict_windows_acl(Path(temp_name))
                _validate_windows_acl(Path(temp_name), kind="new archive shard file", parent_path=archive_dir)
            os.replace(temp_name, destination)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        marker_rows.append({"shard": name, "contract_version": CONTRACT_VERSION, "utc_day": day, "source_commit": commit,
                            "sha256": digest, "compressed_sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
                            "row_count": len(records), "record_types": sorted({item["table"] for item in records}),
                            "config_hashes": {item["name"]: item["sha256"] for item in config_records},
                            "missing_dependencies": sorted(dependencies_by_day.get(day, set())),
                            "input_completeness": "partial_missing_data" if dependencies_by_day.get(day) else "complete"})
        shard_results.append({"shard": name, "sha256": digest, "rows": len(records)})
    new_days = {item["utc_day"] for item in marker_rows}
    manifest = {"contract_version": CONTRACT_VERSION, "generated_at": now.isoformat(), "cutoff_utc": cutoff.isoformat(),
                "application_version": "0.1.0", "shards": [item for item in prior_shards if item.get("utc_day") not in new_days] + marker_rows}
    manifest_data = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    _write_manifest_atomic(archive_dir, manifest_path, manifest_data)
    try:
        for item in marker_rows:
            db.execute("INSERT OR IGNORE INTO archive_markers VALUES(?,?,?,?,?,?,?)",
                       (hashlib.sha256((item["shard"] + item["sha256"]).encode()).hexdigest(), CONTRACT_VERSION,
                        item["shard"], now.isoformat(), cutoff.isoformat(), item["row_count"], item["sha256"]))
        for table, pairs in ids.items():
            key = TABLE_FIELDS[table][0]
            for _, value in pairs:
                db.execute(f"DELETE FROM {table} WHERE {key}=?", (value,))
        db.commit()
    except Exception:
        db.rollback()
        db.close()
        raise
    db.close()
    return {"status": "ok", "shards": shard_results, "rows_archived": sum(item["rows"] for item in shard_results),
            "cutoff_utc": cutoff.isoformat(), "manifest": str(manifest_path)}


def replay_preflight(archive_dir: str | Path, *, start: str, end: str, current_version: bool = False,
                     executable_commit: str | None = None) -> dict[str, Any]:
    """Verify complete archive inputs and make version selection explicit."""
    start_dt, end_dt = _stamp(start), _stamp(end)
    if end_dt <= start_dt:
        raise ArchiveError("replay end must be later than start")
    requested_root = _canonical_directory(Path(archive_dir), allow_missing=True)
    if not requested_root.exists():
        return {"status": "incomplete_inputs", "missing": ["manifest-v1.json"], "successful": False}
    root = _canonical_directory(requested_root, allow_missing=False)
    data_root = root.parent.parent if root.parent.name == "data" else root.parent
    if root.parent.name == "data":
        _validate_existing_layout(data_root)
    _validate_directory(root, data_root)
    manifest_path = root / "manifest-v1.json"
    if manifest_path.exists():
        _reject_reparse(manifest_path)
        if os.name == "nt":
            _validate_windows_acl(manifest_path, kind="archive manifest file", parent_path=root)
    if not manifest_path.exists():
        return {"status": "incomplete_inputs", "missing": ["manifest-v1.json"], "successful": False}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "integrity_failed", "missing": [], "successful": False}
    if not isinstance(manifest, dict) or not isinstance(manifest.get("shards"), list):
        return {"status": "integrity_failed", "missing": [], "successful": False}
    if manifest.get("contract_version") != CONTRACT_VERSION:
        return {"status": "unavailable_version", "contract_version": manifest.get("contract_version"), "successful": False}
    wanted = {d.strftime("%Y-%m-%d") for d in _days(start_dt, end_dt)}
    entries = {}
    for item in manifest["shards"]:
        if (not isinstance(item, dict) or not isinstance(item.get("utc_day"), str) or
                not isinstance(item.get("shard"), str) or not isinstance(item.get("sha256"), str) or
                not isinstance(item.get("compressed_sha256"), str) or
                not isinstance(item.get("row_count"), int) or isinstance(item.get("row_count"), bool) or
                not isinstance(item.get("source_commit"), str) or item["utc_day"] in entries or
                not isinstance(item.get("record_types"), list) or not isinstance(item.get("config_hashes"), dict) or
                not isinstance(item.get("missing_dependencies"), list) or
                item.get("input_completeness") not in {"complete", "partial_missing_data"} or
                (bool(item.get("missing_dependencies")) != (item.get("input_completeness") == "partial_missing_data")) or
                not _valid_utc_day(item["utc_day"])):
            return {"status": "integrity_failed", "missing": [], "successful": False}
        entries[item["utc_day"]] = item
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
        _reject_reparse(path) if path.exists() else None
        if not path.is_file():
            missing.append(day)
            continue
        try:
            if os.name == "nt":
                _validate_windows_acl(path, kind="archive shard file", parent_path=root)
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
        if (not isinstance(records, list) or len(row_records) + sum(
                1 for record in records if isinstance(record, dict) and record.get("kind") == "config") != len(records) or
                any(not isinstance(record.get("table"), str) or record.get("table") not in TABLE_FIELDS
                    for record in row_records)):
            integrity.append(day)
            continue
        doc_missing = doc.get("missing_dependencies") if isinstance(doc, dict) else None
        declared_missing = set(doc_missing) if isinstance(doc_missing, list) and all(isinstance(item, str) for item in doc_missing) else set()
        if any(not isinstance(record.get("value"), dict) or
               not _archived_row_is_valid(record["table"], record["value"], declared_missing)
               for record in row_records):
            integrity.append(day)
            continue
        actual_types = sorted({record.get("table") for record in row_records})
        config_records = [record for record in records if isinstance(record, dict) and record.get("kind") == "config"] if isinstance(records, list) else []
        actual_config_hashes = {record.get("name"): record.get("sha256") for record in config_records}
        missing_dependencies = doc.get("missing_dependencies") if isinstance(doc, dict) else None
        if (len(config_records) != 3 or set(actual_config_hashes) != {"plans.toml", "metrics.toml", "acceptance.toml"} or
                len(actual_config_hashes) != len(config_records)):
            integrity.append(day)
            continue
        if (hashlib.sha256(compressed).hexdigest() != entry.get("compressed_sha256") or
                hashlib.sha256(raw).hexdigest() != entry.get("sha256") or
                not isinstance(doc, dict) or doc.get("contract_version") != CONTRACT_VERSION or doc.get("utc_day") != day or
                doc.get("source_commit") != entry.get("source_commit") or
                len(row_records) != entry.get("row_count") or entry.get("record_types") != actual_types or
                actual_types != sorted(set(actual_types) & set(TABLE_FIELDS)) or
                entry.get("config_hashes") != actual_config_hashes or
                not isinstance(missing_dependencies, list) or entry.get("missing_dependencies") != missing_dependencies):
            integrity.append(day)
        else:
            source_commits.add(entry.get("source_commit"))
    if integrity:
        return {"status": "integrity_failed", "days": integrity, "successful": False}
    if missing:
        return {"status": "incomplete_inputs", "missing": missing, "successful": False}
    missing_dependencies = sorted({dependency for day in wanted for dependency in entries[day].get("missing_dependencies", [])})
    if missing_dependencies:
        return {"status": "partial_missing_data", "missing_dependencies": missing_dependencies,
                "successful": False}
    if current_version:
        selected = "current"
    else:
        selected = "historical"
        required_commits = sorted(value for value in source_commits if value)
        if not executable_commit or len(required_commits) != 1 or executable_commit != required_commits[0]:
            return {"status": "unavailable_version", "required_commits": required_commits,
                    "selected_version": selected, "successful": False}
        return {"status": "unavailable_version", "required_commits": required_commits,
                "reason": "historical dependency artifacts are not archived or restored", "selected_version": selected,
                "successful": False}
    return {"status": "ready", "selected_version": selected, "source_commits": sorted(source_commits),
            "days": sorted(wanted), "successful": False, "note": "Preflight only; metric replay execution is not implemented in this candidate."}


def replay_current(archive_dir: str | Path, *, start: str, end: str, metric_id: str = "A01",
                   window: str | None = None, revision: str) -> dict[str, Any]:
    """Execute a current-code replay in a disposable SQLite ledger after full preflight."""
    checked = replay_preflight(archive_dir, start=start, end=end, current_version=True)
    if checked.get("status") != "ready":
        return checked

    # Read only the exact days already covered by preflight. The archived rows and
    # configs are staged into an isolated DB; no caller ledger or report is opened.
    records: list[dict[str, Any]] = []
    root = Path(archive_dir)
    manifest = json.loads((root / "manifest-v1.json").read_text(encoding="utf-8"))
    entries = {entry["utc_day"]: entry for entry in manifest["shards"]}
    for day in checked["days"]:
        compressed = (root / f"{day}.jsonl.gz").read_bytes()
        if len(compressed) > 512 * 1024 * 1024:
            return {"status": "integrity_failed", "days": [day], "successful": False}
        with gzip.open(root / f"{day}.jsonl.gz", "rb") as stream:
            raw = stream.read(256 * 1024 * 1024 + 1)
        entry = entries[day]
        if len(raw) > 256 * 1024 * 1024:
            return {"status": "integrity_failed", "days": [day], "successful": False}
        document = json.loads(raw)
        if (hashlib.sha256(compressed).hexdigest() != entry["compressed_sha256"] or
                hashlib.sha256(raw).hexdigest() != entry["sha256"] or
                document.get("utc_day") != day or document.get("source_commit") != entry["source_commit"] or
                not isinstance(document.get("records"), list)):
            return {"status": "integrity_failed", "days": [day], "successful": False}
        for record in document["records"]:
            if not isinstance(record, dict) or record.get("kind") not in {"row", "config"}:
                return {"status": "integrity_failed", "days": [day], "successful": False}
            if record["kind"] == "row" and (
                    not isinstance(record.get("table"), str) or record.get("table") not in TABLE_FIELDS or
                    not isinstance(record.get("value"), dict) or
                    not _archived_row_is_valid(record["table"], record["value"], set(entry.get("missing_dependencies", [])))):
                return {"status": "integrity_failed", "days": [day], "successful": False}
        records.extend(document["records"])
    configs = {record["name"]: record["value"] for record in records if record["kind"] == "config"}
    plans, metric_defs, acceptance_defs = configs["plans.toml"], configs["metrics.toml"], configs["acceptance.toml"]
    if metric_id not in metric_defs:
        return {"status": "unavailable_version", "selected_version": "current",
                "reason": f"metric {metric_id} is absent from archived config", "successful": False}

    import tempfile
    from .ops.acceptance import evaluate_predicate
    from .ops.evaluator import evaluate, window_bounds
    from .ops.reconciler import build_expected_occurrences
    from .storage import init_db, rows, upsert_metric_results, upsert_occurrences

    replay_window = window or f"{_stamp(start).date().isoformat()} UTC"
    window_bounds(replay_window)
    with tempfile.TemporaryDirectory(prefix="orca-ops-replay-") as temporary:
        db_path = Path(temporary) / "replay.sqlite"
        db = init_db(db_path)
        for record in records:
            if record["kind"] != "row":
                continue
            table, value = record["table"], record["value"]
            columns = TABLE_FIELDS[table]
            db.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                       tuple(value.get(column) for column in columns))
        db.commit()

        observed = []
        collection = []
        for item in rows(db, "observations"):
            try:
                payload = json.loads(item["payload_json"])
                observed.append(payload)
                if not str(item["source_id"]).startswith("run:"):
                    collection.append({"automation_id": item["automation_id"], "observed_at": item["observed_at"],
                                       "truncated": bool(item["truncated"])})
            except (json.JSONDecodeError, TypeError):
                collection.append({"automation_id": item["automation_id"], "observed_at": item["observed_at"],
                                   "truncated": True})
        collection.extend({"automation_id": item["automation_id"], "observed_at": item["observed_at"],
                           "truncated": bool(item["truncated"])} for item in rows(db, "collection_attempts"))
        occurrences = build_expected_occurrences(plans, (_stamp(start).isoformat(), _stamp(end).isoformat()), observed,
                                                  collection_observations=collection)
        upsert_occurrences(db, occurrences)
        if metric_id in {"A02", "A04"}:
            payloads = {}
            for item in rows(db, "observations"):
                try:
                    payload = json.loads(item["payload_json"])
                except (json.JSONDecodeError, TypeError):
                    continue
                payloads[item["source_id"]] = payload
                if str(item["source_id"]).startswith("run:"):
                    payloads["orca-run:" + str(item["source_id"])[4:]] = payload
            predicates = {item["applies_to"]["automation_id"]: item for item in acceptance_defs}
            enriched = []
            for occurrence in rows(db, "expected_occurrences"):
                run = payloads.get(str(occurrence.get("evidence_ref") or ""), {})
                item = {**occurrence, "run": run}
                if metric_id == "A04":
                    predicate = predicates.get(str(occurrence["automation_id"]))
                    verification = evaluate_predicate(predicate, run, [occurrence["evidence_ref"]]
                                                      if occurrence.get("evidence_ref") else []) if predicate else None
                    item["verdict"] = verification["verdict"] if verification else "NOT_RUN"
                    item["checks"] = verification["checks"] if verification else []
                enriched.append(item)
            occurrences = enriched
        result = evaluate(metric_id, occurrences, metric_defs[metric_id], window=replay_window)
        if metric_id == "A04":
            result["checks"] = [check for item in occurrences for check in item.get("checks", [])]
        result["result_id"] = hashlib.sha256(f"{revision}:{result['result_id']}".encode()).hexdigest()
        result["revision"] = revision
        upsert_metric_results(db, [result])
        staged_rows = {table: len(rows(db, table)) for table in TABLE_FIELDS}
        db.close()
    return {"status": "replayed", "selected_version": "current", "revision": revision,
            "days": checked["days"], "metric": result, "staged_rows": staged_rows, "successful": True}


def _archived_row_is_valid(table: str, value: dict[str, Any], missing_dependencies: set[str]) -> bool:
    """Validate an archived ledger row against its table projection contract."""
    if table not in TABLE_FIELDS or set(value) - set(TABLE_FIELDS[table]):
        return False
    missing_columns = set(TABLE_FIELDS[table]) - set(value)
    for field in missing_columns:
        if (field not in HARMLESS_ARCHIVE_OMISSIONS.get(table, set()) and
                f"{table}.{field}" not in missing_dependencies):
            return False
    for field, item in value.items():
        if item is None:
            if field not in NULLABLE_TABLE_FIELDS.get(table, set()):
                return False
            continue
        if table == "observations" and field == "payload_json":
            if not isinstance(item, str):
                return False
            try:
                payload = json.loads(item)
            except (TypeError, json.JSONDecodeError):
                return False
            if not isinstance(payload, dict) or set(payload) - TOP_LEVEL_FIELDS:
                return False
            continue
        if table == "metric_results" and field in {"exclusions_json", "evidence_refs_json", "checks_json"}:
            if not isinstance(item, str):
                return False
            try:
                json.loads(item)
            except json.JSONDecodeError:
                return False
            return False  # These fields are excluded from the archive projection.
        if table == "metric_results" and field in {"window", "revision_reason"}:
            return False  # Free text is represented only by missing_dependencies.
        if _safe_projected_value(field, item) is None:
            return False
    return True


def _days(start: datetime, end: datetime):
    day = start.date()
    while datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) < end:
        yield datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
        day += timedelta(days=1)


def _valid_utc_day(value: str) -> bool:
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d") == value
    except ValueError:
        return False
